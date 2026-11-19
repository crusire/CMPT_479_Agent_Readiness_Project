"""
Step 1: select repositories for the context-file study.

Pass A filters AIDev metadata (no cloning).
Pass B blobless-clones the candidates and reads each repo's context-file history.

Outputs (in OUT_DIR):
  funnel.csv                 repos/PRs remaining after each filter (for the methods section)
  context_file_history.csv   every commit that touched a context file (reused in Phase 2)
  selected_repos.csv         final repo sample with before/after PR counts
  prs_selected.csv           closed agentic PRs in the final sample
  clone_failures.csv         repos that could not be cloned

Requirements: Python 3.9+, pandas, pyarrow, git on PATH.
Run:  python select_repos.py
"""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# CONFIG: check these against the actual AIDev files before running
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent   # paths below are relative to this script's folder

# Option A: read the AIDev tables straight from Hugging Face (needs: pip install huggingface_hub).
# To use local copies instead, set these to the file names (e.g. "all_pull_request.parquet");
# the script then looks next to this script and in a "data" subfolder, and falls back to
# Hugging Face if they are not found.
HF_DATASET = "hf://datasets/hao-li/AIDev"
PR_FILE = f"{HF_DATASET}/all_pull_request.parquet"
REPO_FILE = f"{HF_DATASET}/all_repository.parquet"

# Column names. Run once with CHECK_COLUMNS_ONLY = True to print the real ones.
COL_PR_ID = "id"
COL_PR_REPO_ID = "repo_id"
COL_PR_STATE = "state"
COL_PR_MERGED_AT = "merged_at"
COL_PR_CREATED_AT = "created_at"
COL_PR_AGENT = "agent"
COL_REPO_ID = "id"
COL_REPO_FULL_NAME = "full_name"   # "owner/name"; used to build the clone URL
COL_REPO_FORK = "is_forked"        # set to None if the column does not exist
COL_REPO_STARS = "stars"
MIN_STARS = 500                      # e.g. 100 to match the curated AIDev subset; 0 = no filter

CHECK_COLUMNS_ONLY = False         # columns already verified; set True to re-check

MIN_CLOSED_PRS_FIRST_CUT = 10      # Pass A: loose cut on all closed PRs
MIN_PRS_AFTER_FILE = 10            # Pass B: closed PRs opened while a context file existed
MIN_PRS_BEFORE_FILE = 5            # for the optional within-repo baseline subset

CONTEXT_FILES = [
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".cursorrules",
]
ROOT_ONLY = True                   # False also matches nested files, e.g. src/AGENTS.md

STOP_BEFORE_CLONING = False        # first run: report the candidate count, then stop
SHALLOW_SINCE = "2024-06-01"      # clone history only from this date (before the earliest AIDev PR)

CLONE_DIR = SCRIPT_DIR / "repos"
OUT_DIR = SCRIPT_DIR / "out"
PARALLEL_CLONES = 8
CLONE_TIMEOUT_SEC = 600


# ---------------------------------------------------------------------------
def load_table(name, columns=None):
    """Read a parquet file from Hugging Face, or from beside the script / a data/ subfolder.

    Only the listed columns are loaded: the PR table's title and body text alone need
    many GB of memory, and the script never uses them.
    """
    if name.startswith("hf://"):
        print(f"Reading {name} from Hugging Face (this can take a few minutes) ...", flush=True)
        try:
            return pd.read_parquet(name, columns=columns)
        except Exception as e:
            sys.exit(f"Could not load {name}: {e}\n"
                     f"Fix: run 'pip install huggingface_hub', check your internet connection, "
                     f"or download the file from https://huggingface.co/datasets/hao-li/AIDev "
                     f"into {SCRIPT_DIR} and set PR_FILE / REPO_FILE to its file name.")
    p = Path(name)
    candidates = [p] if p.is_absolute() else [SCRIPT_DIR / p, SCRIPT_DIR / "data" / p]
    for c in candidates:
        if c.exists():
            print(f"Loading {c} ...", flush=True)
            return pd.read_parquet(c, columns=columns)
    remote = f"{HF_DATASET}/{p.name}"
    print(f"{p.name} not found locally ({', '.join(str(c) for c in candidates)}).")
    print(f"Reading it from Hugging Face instead: {remote} (this can take a few minutes) ...", flush=True)
    try:
        return pd.read_parquet(remote, columns=columns)
    except Exception as e:
        sys.exit(f"Could not load {p.name}: {e}\n"
                 f"Fix: download it from https://huggingface.co/datasets/hao-li/AIDev "
                 f"into {SCRIPT_DIR}, or run: pip install huggingface_hub")


def log_funnel(funnel, step, repo_count, pr_count):
    funnel.append({"step": step, "repos": repo_count, "prs": pr_count})
    print(f"[funnel] {step}: {repo_count} repos, {pr_count} PRs")


def check_columns(prs, repos):
    print("PR columns:  ", list(prs.columns))
    print("Repo columns:", list(repos.columns))
    needed_pr = [COL_PR_REPO_ID, COL_PR_STATE, COL_PR_MERGED_AT, COL_PR_CREATED_AT, COL_PR_AGENT]
    needed_repo = [COL_REPO_ID, COL_REPO_FULL_NAME] + ([COL_REPO_FORK] if COL_REPO_FORK else [])
    missing = [c for c in needed_pr if c not in prs.columns] + \
              [c for c in needed_repo if c not in repos.columns]
    if missing:
        print("Missing columns, fix CONFIG:", missing)
        sys.exit(1)
    print("All configured columns found.")


def pathspecs():
    if ROOT_ONLY:
        return CONTEXT_FILES
    return [f":(glob)**/{f}" for f in CONTEXT_FILES]


def clone(full_name):
    target = CLONE_DIR / full_name.replace("/", "__")
    if target.exists():
        return full_name, True, "already cloned"
    url = f"https://github.com/{full_name}.git"
    try:
        r = subprocess.run(
            ["git", "clone", "--quiet", "--filter=blob:none", f"--shallow-since={SHALLOW_SINCE}",
            "--no-checkout", url, str(target)],
            capture_output=True, text=True, timeout=CLONE_TIMEOUT_SEC,
            env={"GIT_TERMINAL_PROMPT": "0", **dict(__import__("os").environ)},
        )
        return full_name, r.returncode == 0, r.stderr.strip()[:200]
    except subprocess.TimeoutExpired:
        return full_name, False, "timeout"


def context_history(full_name):
    """Commits on the default branch (HEAD) that touched a context file."""
    repo_dir = CLONE_DIR / full_name.replace("/", "__")
    r = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "HEAD",
         "--format=COMMIT%x09%H%x09%cI", "--name-status", "--", *pathspecs()],
        capture_output=True, text=True,
    )
    rows, sha, date = [], None, None
    for line in r.stdout.splitlines():
        if line.startswith("COMMIT\t"):
            _, sha, date = line.split("\t")
        elif line.strip() and sha:
            parts = line.split("\t")
            rows.append({"full_name": full_name, "sha": sha, "committed_at": date,
                         "status": parts[0][0], "path": parts[-1]})
    return rows


# ---------------------------------------------------------------------------
def main():
    OUT_DIR.mkdir(exist_ok=True)
    CLONE_DIR.mkdir(exist_ok=True)
    funnel = []

    pr_cols = [COL_PR_ID, COL_PR_REPO_ID, COL_PR_STATE, COL_PR_MERGED_AT,
               COL_PR_CREATED_AT, COL_PR_AGENT]
    repo_cols = [COL_REPO_ID, COL_REPO_FULL_NAME] + \
                [c for c in (COL_REPO_FORK, COL_REPO_STARS) if c]
    prs = load_table(PR_FILE, columns=pr_cols)
    repos = load_table(REPO_FILE, columns=repo_cols)
    check_columns(prs, repos)
    if CHECK_COLUMNS_ONLY:
        print("CHECK_COLUMNS_ONLY is True: set it to False to run the selection.")
        return

    # ---------------- Pass A: metadata filters ----------------
    log_funnel(funnel, "All AIDev PRs", prs[COL_PR_REPO_ID].nunique(), len(prs))
    dates = pd.to_datetime(prs[COL_PR_CREATED_AT], utc=True, errors="coerce")
    print(f"PR creation dates in this AIDev snapshot: {dates.min()} to {dates.max()}")
    del dates

    prs = prs[prs[COL_PR_STATE] == "closed"].reset_index(drop=True)
    prs["merged"] = prs[COL_PR_MERGED_AT].notna().astype(int)
    prs[COL_PR_CREATED_AT] = pd.to_datetime(prs[COL_PR_CREATED_AT], utc=True)
    log_funnel(funnel, "Closed PRs", prs[COL_PR_REPO_ID].nunique(), len(prs))

    if COL_REPO_FORK:
        # Handles real booleans as well as strings such as "False"/"True"
        is_fork = repos[COL_REPO_FORK].astype(str).str.strip().str.lower().isin(["true", "1", "yes"])
        repos = repos[~is_fork]
    prs = prs[prs[COL_PR_REPO_ID].isin(repos[COL_REPO_ID])]
    log_funnel(funnel, "Non-fork repos", prs[COL_PR_REPO_ID].nunique(), len(prs))

    if MIN_STARS > 0:
        stars = pd.to_numeric(repos[COL_REPO_STARS], errors="coerce").fillna(0)
        repos = repos[stars >= MIN_STARS]
        prs = prs[prs[COL_PR_REPO_ID].isin(repos[COL_REPO_ID])]
        log_funnel(funnel, f">= {MIN_STARS} stars", prs[COL_PR_REPO_ID].nunique(), len(prs))

    counts = prs.groupby(COL_PR_REPO_ID).size()
    candidate_ids = counts[counts >= MIN_CLOSED_PRS_FIRST_CUT].index
    prs = prs[prs[COL_PR_REPO_ID].isin(candidate_ids)]
    log_funnel(funnel, f">= {MIN_CLOSED_PRS_FIRST_CUT} closed PRs", len(candidate_ids), len(prs))

    id_to_name = repos.set_index(COL_REPO_ID)[COL_REPO_FULL_NAME]
    candidate_names = id_to_name.loc[id_to_name.index.intersection(candidate_ids)].tolist()

    # ---------------- Pass B: clone and read history ----------------
    print(f"\n{len(candidate_names)} candidate repos to clone.")
    cand = pd.DataFrame({"full_name": candidate_names})
    cand["url"] = "https://github.com/" + cand["full_name"]
    cand["closed_agentic_prs"] = cand["full_name"].map(
        {id_to_name[i]: int(counts[i]) for i in candidate_ids if i in id_to_name.index})
    cand.sort_values("closed_agentic_prs", ascending=False).to_csv(
        OUT_DIR / "candidate_repos.csv", index=False)
    print(f"Candidate list written to {OUT_DIR / 'candidate_repos.csv'}")
    if STOP_BEFORE_CLONING:
        pd.DataFrame(funnel).to_csv(OUT_DIR / "funnel.csv", index=False)
        print("STOP_BEFORE_CLONING is True: stopping here. "
              "Set it to False (or tighten the Pass A filters) and rerun.")
        return

    print(f"Cloning ({PARALLEL_CLONES} at a time); already-cloned repos are skipped...")
    results = []
    with ThreadPoolExecutor(PARALLEL_CLONES) as pool:
        for i, res in enumerate(pool.map(clone, candidate_names), 1):
            results.append(res)
            if i % 25 == 0 or i == len(candidate_names):
                failed = sum(1 for _, ok, _ in results if not ok)
                print(f"  cloned {i}/{len(candidate_names)} ({failed} failed)", flush=True)
    failures = [{"full_name": n, "error": e} for n, ok, e in results if not ok]
    pd.DataFrame(failures).to_csv(OUT_DIR / "clone_failures.csv", index=False)
    cloned = [n for n, ok, _ in results if ok]
    print(f"Cloned {len(cloned)}, failed {len(failures)}")

    history = []
    for i, name in enumerate(cloned, 1):
        history.extend(context_history(name))
        if i % 50 == 0:
            print(f"  read history for {i}/{len(cloned)} repos")
    hist = pd.DataFrame(history, columns=["full_name", "sha", "committed_at", "status", "path"])
    hist["committed_at"] = pd.to_datetime(hist["committed_at"], utc=True)
    hist.to_csv(OUT_DIR / "context_file_history.csv", index=False)

    name_to_id = {v: k for k, v in id_to_name.items()}
    first_file = (hist.groupby("full_name")["committed_at"].min()
                      .rename("first_file_date").reset_index())
    first_file[COL_PR_REPO_ID] = first_file["full_name"].map(name_to_id)

    prs = prs.merge(first_file, on=COL_PR_REPO_ID, how="inner")
    log_funnel(funnel, "Has a context file", prs[COL_PR_REPO_ID].nunique(), len(prs))

    # ---------------- Thresholds ----------------
    prs["after_file"] = prs[COL_PR_CREATED_AT] >= prs["first_file_date"]
    per_repo = prs.groupby(COL_PR_REPO_ID).agg(
        full_name=("full_name", "first"),
        prs_after=("after_file", "sum"),
        prs_total=("after_file", "size"),
    )
    per_repo["prs_before"] = per_repo["prs_total"] - per_repo["prs_after"]
    selected = per_repo[per_repo["prs_after"] >= MIN_PRS_AFTER_FILE].copy()
    selected["has_baseline"] = selected["prs_before"] >= MIN_PRS_BEFORE_FILE

    prs_sel = prs[prs[COL_PR_REPO_ID].isin(selected.index)]
    log_funnel(funnel, f">= {MIN_PRS_AFTER_FILE} PRs after file created",
               len(selected), len(prs_sel))

    selected.to_csv(OUT_DIR / "selected_repos.csv")
    prs_sel.to_csv(OUT_DIR / "prs_selected.csv", index=False)
    pd.DataFrame(funnel).to_csv(OUT_DIR / "funnel.csv", index=False)

    # ---------------- Summary ----------------
    after = prs_sel[prs_sel["after_file"]]
    print("\n=== Summary ===")
    print(f"Selected repos: {len(selected)} ({int(selected['has_baseline'].sum())} with a before-file baseline)")
    print(f"PRs after file: {len(after)}, rejected: {int((after['merged'] == 0).sum())}")
    print("Merge rate by agent (after file):")
    print(after.groupby(COL_PR_AGENT)["merged"].agg(["mean", "size"]).round(3))
    if (after["merged"] == 0).sum() < 150:
        print("WARNING: fewer than 150 rejected PRs; consider lowering MIN_PRS_AFTER_FILE.")


if __name__ == "__main__":
    main()
