"""
Phase 2: link each selected PR to the context-file versions that existed when it was opened,
and record whether the repo had tests and CI at that moment.

Method: for each PR, find the last commit on the repo's main branch (first-parent history of
HEAD) at or before the PR's creation time, then read the file tree at that commit. A context
file's version is identified by its git blob hash, so identical file contents share one version
and each unique version is downloaded and classified only once.

Inputs (from select_repos.py):
  out/prs_selected.csv
  repos/<owner>__<name>/      blobless clones

Outputs (in out/):
  prs_versions.csv    one row per PR: main-branch commit, context-file versions, loaded file, tests/CI
  versions.csv        one row per unique context-file version: blob hash, repo, path, word count
  versions/<blob>.txt the text of each unique version (input to Phase 3 classification)
  match_failures.csv  repos or blobs that could not be read

Run:  python match_versions.py
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
PRS_FILE = SCRIPT_DIR / "out" / "prs_sampled.csv"   # use prs_selected.csv to run on all repos
CLONE_DIR = SCRIPT_DIR / "repos"
OUT_DIR = SCRIPT_DIR / "out"
VERSION_DIR = OUT_DIR / "versions"

COL_PR_ID = "id"
COL_PR_CREATED_AT = "created_at"
COL_PR_AGENT = "agent"
COL_FULL_NAME = "full_name"        # added by select_repos.py

CONTEXT_FILES = [
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".cursorrules",
]

# Which files each agent loads, in order of preference. Matched by lowercase substring of the
# AIDev agent name. VERIFY these against each tool's documentation for Dec 2024 - Aug 2025
# (the AIDev window): several tools added AGENTS.md support around or after the cutoff.
AGENT_LOADS = {
    "codex":   ["AGENTS.md"],
    "claude":  ["CLAUDE.md"],
    "copilot": [".github/copilot-instructions.md"],
    "cursor":  [".cursorrules"],
    "devin":   ["AGENTS.md"],      # VERIFY: unsure which files Devin loaded in this period
    "jules":   ["AGENTS.md"],      # VERIFY: Jules reads AGENTS.md, per its documentation
}

# Heuristics for the tests and CI controls. State them in the methods section.
TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "specs", "testing"}
TEST_FILE_PATTERNS = ("test_", "_test.", ".test.", ".spec.", "test.java", "tests.cs")
CI_PREFIXES = (".github/workflows/", ".circleci/", ".gitlab-ci", ".travis.yml",
               "jenkinsfile", "azure-pipelines", "bitbucket-pipelines")

PARALLEL_BLOB_FETCHES = 8


# ---------------------------------------------------------------------------
def repo_dir(full_name):
    return CLONE_DIR / full_name.replace("/", "__")


def git(full_name, *args):
    r = subprocess.run(["git", "-C", str(repo_dir(full_name)), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    return r.stdout


def main_timeline(full_name):
    """First-parent history of the default branch: when each commit landed on it."""
    out = git(full_name, "log", "HEAD", "--first-parent", "--format=%H%x09%cI")
    rows = [line.split("\t") for line in out.splitlines() if line]
    df = pd.DataFrame(rows, columns=["main_sha", "main_date"])
    df["main_date"] = pd.to_datetime(df["main_date"], utc=True)
    return df.sort_values("main_date")


def tree_facts(full_name, sha):
    """Context-file blobs, plus tests/CI presence, in the tree at one commit."""
    out = git(full_name, "ls-tree", "-r", sha)
    blobs, has_tests, has_ci = {}, False, False
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        mode, kind, blob = meta.split()
        if kind != "blob":
            continue
        if path in CONTEXT_FILES:
            blobs[path] = blob
        low = path.lower()
        name = low.rsplit("/", 1)[-1]
        if not has_tests and (set(low.split("/")[:-1]) & TEST_DIR_NAMES
                              or any(p in name for p in TEST_FILE_PATTERNS)):
            has_tests = True
        if not has_ci and (low.startswith(CI_PREFIXES) or name.startswith(CI_PREFIXES)):
            has_ci = True
    return blobs, has_tests, has_ci


def loaded_file(agent, blobs):
    agent = str(agent).lower()
    for key, files in AGENT_LOADS.items():
        if key in agent:
            for f in files:
                if f in blobs:
                    return f
            return None
    return None


def fetch_blob(job):
    full_name, blob = job
    target = VERSION_DIR / f"{blob}.txt"
    if target.exists():
        return full_name, blob, True, ""
    try:
        text = git(full_name, "cat-file", "-p", blob)   # blobless clone fetches it on demand
        target.write_text(text, encoding="utf-8")
        return full_name, blob, True, ""
    except Exception as e:
        return full_name, blob, False, str(e)


# ---------------------------------------------------------------------------
def main():
    VERSION_DIR.mkdir(parents=True, exist_ok=True)
    prs = pd.read_csv(PRS_FILE)
    prs[COL_PR_CREATED_AT] = pd.to_datetime(prs[COL_PR_CREATED_AT], utc=True)
    failures, rows = [], []

    repos = prs[COL_FULL_NAME].unique()
    for i, name in enumerate(repos, 1):
        group = prs[prs[COL_FULL_NAME] == name].sort_values(COL_PR_CREATED_AT)
        try:
            timeline = main_timeline(name)
        except Exception as e:
            failures.append({"full_name": name, "blob": "", "error": f"log: {e}"})
            continue

        # Last main-branch commit at or before each PR was opened
        matched = pd.merge_asof(group, timeline, left_on=COL_PR_CREATED_AT,
                                right_on="main_date", direction="backward")

        cache = {}
        for _, pr in matched.iterrows():
            row = {COL_PR_ID: pr[COL_PR_ID], COL_FULL_NAME: name,
                   "main_sha": pr["main_sha"], "main_date": pr["main_date"]}
            if pd.isna(pr["main_sha"]):
                rows.append(row)            # PR predates the default branch history
                continue
            sha = pr["main_sha"]
            if sha not in cache:
                try:
                    cache[sha] = tree_facts(name, sha)
                except Exception as e:
                    failures.append({"full_name": name, "blob": "", "error": f"ls-tree {sha}: {e}"})
                    cache[sha] = ({}, None, None)
            blobs, has_tests, has_ci = cache[sha]

            lf = loaded_file(pr[COL_PR_AGENT], blobs)
            row.update({
                "has_tests": has_tests,
                "has_ci": has_ci,
                "n_context_files": len(blobs),
                "loaded_file": lf,
                "loaded_blob": blobs.get(lf) if lf else None,
                # Files present that this agent does NOT load: input for the H4 placebo test
                "unloaded_blobs": ";".join(b for f, b in blobs.items() if f != lf),
            })
            for f in CONTEXT_FILES:
                row[f"blob::{f}"] = blobs.get(f)
            rows.append(row)

        if i % 25 == 0 or i == len(repos):
            print(f"  matched {i}/{len(repos)} repos", flush=True)

    links = pd.DataFrame(rows)
    out = prs.merge(links, on=[COL_PR_ID, COL_FULL_NAME], how="left")
    out.to_csv(OUT_DIR / "prs_versions.csv", index=False)

    # ---------------- Download each unique version once ----------------
    blob_cols = [c for c in links.columns if c.startswith("blob::")]
    versions = (links.melt(id_vars=[COL_FULL_NAME], value_vars=blob_cols,
                           var_name="path", value_name="blob")
                     .dropna(subset=["blob"]))
    versions["path"] = versions["path"].str.replace("blob::", "", regex=False)
    versions = versions.drop_duplicates(["blob"])
    print(f"\nFetching {len(versions)} unique context-file versions...")

    jobs = list(zip(versions[COL_FULL_NAME], versions["blob"]))
    with ThreadPoolExecutor(PARALLEL_BLOB_FETCHES) as pool:
        for name, blob, ok, err in pool.map(fetch_blob, jobs):
            if not ok:
                failures.append({"full_name": name, "blob": blob, "error": err})

    def words(blob):
        p = VERSION_DIR / f"{blob}.txt"
        return len(p.read_text(encoding="utf-8").split()) if p.exists() else None
    versions["word_count"] = versions["blob"].map(words)
    versions.to_csv(OUT_DIR / "versions.csv", index=False)
    pd.DataFrame(failures).to_csv(OUT_DIR / "match_failures.csv", index=False)

    # ---------------- Summary ----------------
    print("\n=== Summary ===")
    print(f"PRs: {len(out)}")
    print(f"PRs matched to a main-branch commit: {out['main_sha'].notna().sum()}")
    print(f"PRs whose agent's own file existed: {out['loaded_blob'].notna().sum()}")
    print(f"Unique context-file versions: {len(versions)}")
    print(f"Failures logged: {len(failures)}")
    print("Loaded-file coverage by agent:")
    print(out.groupby(COL_PR_AGENT)["loaded_blob"].apply(lambda s: s.notna().mean()).round(3))


if __name__ == "__main__":
    main()