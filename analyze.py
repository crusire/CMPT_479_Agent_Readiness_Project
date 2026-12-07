"""
Phase 4-5: analysis of context-file content vs. agentic-PR merge outcomes.

Input:   out/analysis_dataset.csv   (from classify_sections.py join)
Output:  out/analysis/
  descriptives.csv     sample size, merge rates by agent, category prevalence and merge rates
  correlations.csv     correlations among category flags and file length
  vif.csv              variance inflation factors for the main model's predictors
  models.csv           every model's coefficients: odds ratio, 95% CI, p-value
  model_fit.csv        N, repos, log-likelihood, AIC, pseudo R-squared per model
  hypotheses.md        H1-H4 evaluated from the model results
  forest_plot.png      category odds ratios: main model vs. without Codex

Method: logistic regression of merged (0/1) with standard errors clustered by repository
(CR1, the same small-sample correction statsmodels uses). Odds ratios for continuous
predictors are per one standard deviation. Implemented with numpy so no extra packages are
needed; if statsmodels is installed, the main model is cross-checked against it.

Run:  python analyze.py
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
OUT_DIR = SCRIPT_DIR / "out"
RES_DIR = OUT_DIR / "analysis"

HF_DATASET = "hf://datasets/hao-li/AIDev"
REPO_FILE = f"{HF_DATASET}/all_repository.parquet"          # stars, language
# Optional controls. Candidate files are tried in order; set a list to [] to skip.
TASK_TYPE_FILES = [f"{HF_DATASET}/all_pr_task_type.parquet", f"{HF_DATASET}/pr_task_type.parquet"]
PR_SIZE_FILES = [f"{HF_DATASET}/all_pr_commit_details.parquet", f"{HF_DATASET}/pr_commit_details.parquet"]

CATEGORIES = ["coding_style", "project_structure", "workflow",
              "architecture", "evolution", "agent_rules"]
LABELS = {"coding_style": "Coding Style", "project_structure": "Project Structure",
          "workflow": "Workflow & Process", "architecture": "Architecture",
          "evolution": "Evolution Context", "agent_rules": "Agent-Specific Rules"}
MIN_PREVALENCE, MAX_PREVALENCE = 0.05, 0.95   # presence flags outside this range are not modeled
MIN_LEVEL_COUNT = 100                         # rarer levels of a categorical control -> "Other"
RUN_PLACEBO = True                            # H4

# Chart tokens (validated two-series palette; text uses ink, not series colors)
C_MAIN, C_ALT = "#257de0", "#f47230"
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


# ---------------------------------------------------------------------------
# Logistic regression with repository-clustered standard errors
# ---------------------------------------------------------------------------
def fit_logit(X, y, groups, max_iter=100):
    """Newton-Raphson logit; CR1 cluster-robust covariance. X includes the constant."""
    Xv, yv = X.to_numpy(float), y.to_numpy(float)
    n, k = Xv.shape
    beta = np.zeros(k)

    def loglik(b):
        eta = Xv @ b
        return np.sum(yv * eta - np.logaddexp(0, eta))

    ll = loglik(beta)
    for _ in range(max_iter):
        p = 1 / (1 + np.exp(-(Xv @ beta)))
        grad = Xv.T @ (yv - p)
        H = (Xv * (p * (1 - p))[:, None]).T @ Xv
        step = np.linalg.solve(H + 1e-10 * np.eye(k), grad)
        t = 1.0
        while t > 1e-8:                       # step-halving keeps the likelihood increasing
            new = beta + t * step
            new_ll = loglik(new)
            if new_ll >= ll - 1e-12:
                break
            t /= 2
        beta, converged = new, abs(new_ll - ll) < 1e-10
        ll = new_ll
        if converged:
            break

    p = 1 / (1 + np.exp(-(Xv @ beta)))
    H = (Xv * (p * (1 - p))[:, None]).T @ Xv
    Hinv = np.linalg.pinv(H)
    scores = Xv * (yv - p)[:, None]
    g = pd.Series(groups).to_numpy()
    S = pd.DataFrame(scores).groupby(g).sum().to_numpy()
    G = S.shape[0]
    corr = (G / (G - 1)) * ((n - 1) / (n - k))
    V = corr * Hinv @ (S.T @ S) @ Hinv

    se = np.sqrt(np.diag(V))
    z = beta / se
    ll0 = n * (yv.mean() * np.log(yv.mean()) + (1 - yv.mean()) * np.log(1 - yv.mean()))
    warn = []
    if np.any(np.abs(beta) > 12):
        warn.append("very large coefficient: possible separation; merge or drop the variable")
    return {"beta": pd.Series(beta, X.columns), "V": pd.DataFrame(V, X.columns, X.columns),
            "se": pd.Series(se, X.columns), "p": pd.Series(2 * stats.norm.sf(np.abs(z)), X.columns),
            "n": n, "groups": G, "loglik": ll, "aic": 2 * k - 2 * ll,
            "pseudo_r2": 1 - ll / ll0, "warnings": warn}


def wald(fit, terms):
    terms = [t for t in terms if t in fit["beta"].index]
    if not terms:
        return np.nan, 0, np.nan
    b = fit["beta"][terms].to_numpy()
    V = fit["V"].loc[terms, terms].to_numpy()
    chi2 = float(b @ np.linalg.pinv(V) @ b)
    return chi2, len(terms), float(stats.chi2.sf(chi2, len(terms)))


def tidy(name, fit):
    b, se = fit["beta"], fit["se"]
    return pd.DataFrame({"model": name, "term": b.index, "coef": b.values, "se": se.values,
                         "odds_ratio": np.exp(b.values),
                         "ci_low": np.exp(b.values - 1.96 * se.values),
                         "ci_high": np.exp(b.values + 1.96 * se.values),
                         "p": fit["p"].values})


# ---------------------------------------------------------------------------
# Data preparation
# ---------------------------------------------------------------------------
def to_bool(s):
    return s.astype(str).str.strip().str.lower().map({"true": 1, "1": 1, "1.0": 1,
                                                      "false": 0, "0": 0, "0.0": 0})


def try_read(paths, columns):
    for p in paths:
        try:
            print(f"  reading {p} ...", flush=True)
            return pd.read_parquet(p, columns=columns)
        except Exception as e:
            print(f"  could not read {p}: {str(e)[:120]}")
    return None


def add_controls(df):
    print("Adding controls from AIDev (skipped with a note if a table cannot be read):")
    repos = try_read([REPO_FILE], ["id", "stars", "language"])
    if repos is not None:
        df = df.merge(repos.rename(columns={"id": "repo_id"}), on="repo_id", how="left")
    tasks = try_read(TASK_TYPE_FILES, ["id", "type"])
    if tasks is not None:
        df = df.merge(tasks.drop_duplicates("id").rename(columns={"type": "task_type"}),
                      on="id", how="left")
    size = try_read(PR_SIZE_FILES, ["pr_id", "additions", "deletions"])
    if size is not None:
        s = size.groupby("pr_id")[["additions", "deletions"]].sum()
        s["pr_lines"] = s["additions"] + s["deletions"]
        df = df.merge(s[["pr_lines"]], left_on="id", right_index=True, how="left")
    return df


def collapse_rare(s, min_count, fill="Unknown"):
    s = s.fillna(fill).astype(str)
    counts = s.value_counts()
    return s.where(s.map(counts) >= min_count, "Other")


def zscore(s):
    return (s - s.mean()) / s.std()


def build_design(df, controls, extra):
    """Constant + dummy-coded categorical controls + numeric controls + extra columns."""
    parts = [pd.Series(1.0, index=df.index, name="const")]
    for col, kind in controls:
        if kind == "cat":
            d = pd.get_dummies(df[col], prefix=col, drop_first=True, dtype=float)
            parts.append(d.loc[:, d.sum() > 0])
        else:
            parts.append(df[col].astype(float))
    for c in extra:
        parts.append(df[c].astype(float))
    return pd.concat(parts, axis=1)


def vif_table(X):
    Z = X.drop(columns="const")
    Z = Z.loc[:, Z.std() > 0]
    out = []
    for c in Z.columns:
        others = np.column_stack([np.ones(len(Z)), Z.drop(columns=c).to_numpy()])
        coef, *_ = np.linalg.lstsq(others, Z[c].to_numpy(), rcond=None)
        resid = Z[c].to_numpy() - others @ coef
        r2 = 1 - resid.var() / Z[c].to_numpy().var()
        out.append({"term": c, "vif": round(1 / max(1 - r2, 1e-12), 2)})
    return pd.DataFrame(out).sort_values("vif", ascending=False)


# ---------------------------------------------------------------------------
def forest_plot(models, path, cats):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker

    series = [(name, label, color, marker) for name, label, color, marker in
              [("m2", "All agents", C_MAIN, "o"), ("m2_no_codex", "Without Codex", C_ALT, "s")]
              if name in models["model"].values]
    fig, ax = plt.subplots(figsize=(7.5, 0.6 * len(cats) + 1.6), dpi=200)
    ys = np.arange(len(cats))[::-1]
    off = np.linspace(-0.15, 0.15, len(series)) if len(series) > 1 else [0]
    for (name, label, color, marker), o in zip(series, off):
        m = models[models["model"] == name].set_index("term")
        for y, c in zip(ys, cats):
            if c not in m.index:
                continue
            r = m.loc[c]
            ax.plot([r.ci_low, r.ci_high], [y + o, y + o], color=color, lw=2,
                    solid_capstyle="round")
            ax.plot(r.odds_ratio, y + o, marker=marker, ms=8, color=color,
                    mec="white", mew=2, label=label)
    ax.axvline(1, color=AXIS, lw=1, zorder=0)
    ax.set_xscale("log")
    sub = models[models["model"].isin([s[0] for s in series]) & models["term"].isin(cats)]
    lo, hi = min(sub["ci_low"].min(), 0.95), max(sub["ci_high"].max(), 1.05)
    ax.set_xlim(lo / 1.08, hi * 1.08)
    nice = [0.25, 0.33, 0.5, 0.67, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 2, 3, 4]
    ticks = [t for t in nice if lo / 1.08 <= t <= hi * 1.08]
    ax.xaxis.set_major_locator(matplotlib.ticker.FixedLocator(ticks))
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.set_yticks(ys, [LABELS.get(c, c) for c in cats], color=INK)
    ax.set_xlabel("Odds ratio for merge (95% CI, log scale)", color=INK2)
    ax.tick_params(colors=INK2, length=0)
    ax.grid(axis="x", color=GRID, lw=0.8)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("Context-file content categories and agentic-PR merge odds",
                 color=INK, loc="left", fontsize=11, pad=28)
    handles, labs = ax.get_legend_handles_labels()
    uniq = dict(zip(labs, handles))
    ax.legend(uniq.values(), uniq.keys(), frameon=False, labelcolor=INK2, ncol=len(uniq),
              loc="lower left", bbox_to_anchor=(0, 1.0), borderaxespad=0.2, handlelength=1.5)
    ax.set_ylim(ys.min() - 0.5, ys.max() + 0.5)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ---------------------------------------------------------------------------
def main():
    RES_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(OUT_DIR / "analysis_dataset.csv", low_memory=False)
    print(f"Loaded {len(df)} PRs")

    df["merged"] = pd.to_numeric(df["merged"], errors="coerce")
    for c in ["has_tests", "has_ci"]:
        df[c] = to_bool(df[c])
    df = df[(df["in_main_analysis"] == 1) & (df["has_loaded_file"] == 1)].copy()
    df = df.dropna(subset=["merged", "has_tests", "has_ci", "loaded_file_words"])
    for k in CATEGORIES:
        df[k] = df[f"loaded_{k}"].fillna(0).astype(int)
    print(f"Main analysis sample: {len(df)} PRs in {df['full_name'].nunique()} repos")

    df = add_controls(df)

    # ---- controls ----
    df["agent_c"] = df["agent"].astype(str)
    q = (pd.to_datetime(df["created_at"], utc=True, errors="coerce")
           .dt.tz_localize(None).dt.to_period("Q"))
    counts = q.value_counts()
    common = sorted(counts[counts >= MIN_LEVEL_COUNT].index)
    nearest = {p: min(common, key=lambda c: abs((c - p).n)) for p in counts.index}
    df["quarter"] = q.map(nearest).astype(str)   # rare quarters folded into the nearest common one
    df["z_log_file_words"] = zscore(np.log1p(df["loaded_file_words"]))
    controls = [("agent_c", "cat"), ("quarter", "cat"), ("has_tests", "num"), ("has_ci", "num")]
    if "stars" in df:
        df["z_log_stars"] = zscore(np.log1p(pd.to_numeric(df["stars"], errors="coerce")
                                            .fillna(df["stars"].median() if df["stars"].notna().any() else 0)))
        df["language_c"] = collapse_rare(df["language"], MIN_LEVEL_COUNT)
        controls += [("z_log_stars", "num"), ("language_c", "cat")]
    if "task_type" in df:
        df["task_type_c"] = collapse_rare(df["task_type"], MIN_LEVEL_COUNT)
        controls.append(("task_type_c", "cat"))
    if "pr_lines" in df:
        covered = df["pr_lines"].notna().mean()
        if covered >= 0.8:
            df["z_log_pr_lines"] = zscore(np.log1p(df["pr_lines"].fillna(df["pr_lines"].median())))
            controls.append(("z_log_pr_lines", "num"))
        else:
            print(f"  PR size covers only {covered:.0%} of PRs; not used as a control")
    print("Controls used:", ", ".join(c for c, _ in controls))

    # ---- descriptives ----
    desc = [{"measure": "PRs", "group": "all", "value": len(df)},
            {"measure": "repositories", "group": "all", "value": df["full_name"].nunique()},
            {"measure": "merge rate", "group": "all", "value": round(df["merged"].mean(), 4)},
            {"measure": "rejected PRs", "group": "all", "value": int((df["merged"] == 0).sum())}]
    for a, g in df.groupby("agent_c"):
        desc += [{"measure": "PRs", "group": a, "value": len(g)},
                 {"measure": "merge rate", "group": a, "value": round(g["merged"].mean(), 4)}]
    for k in CATEGORIES:
        prev = df[k].mean()
        desc += [{"measure": "prevalence (file has category)", "group": LABELS[k], "value": round(prev, 4)},
                 {"measure": "merge rate with category", "group": LABELS[k],
                  "value": round(df.loc[df[k] == 1, "merged"].mean(), 4) if prev > 0 else np.nan},
                 {"measure": "merge rate without category", "group": LABELS[k],
                  "value": round(df.loc[df[k] == 0, "merged"].mean(), 4) if prev < 1 else np.nan},
                 {"measure": "mean word share", "group": LABELS[k],
                  "value": round(df[f"{k}_share"].mean(), 4) if f"{k}_share" in df else np.nan}]
    pd.DataFrame(desc).to_csv(RES_DIR / "descriptives.csv", index=False)
    print(f"\nMerge rate {df['merged'].mean():.3f}; rejected PRs {int((df['merged'] == 0).sum())}")

    modeled = [k for k in CATEGORIES if MIN_PREVALENCE <= df[k].mean() <= MAX_PREVALENCE]
    excluded = [k for k in CATEGORIES if k not in modeled]
    print("Category prevalence (share of PRs whose loaded file has it):")
    for k in CATEGORIES:
        flag = "" if k in modeled else "  <- outside 5-95%: reported descriptively, not modeled"
        print(f"  {LABELS[k]:<22} {df[k].mean():.3f}{flag}")

    df[modeled + ["z_log_file_words"]].corr().round(3).to_csv(RES_DIR / "correlations.csv")

    # ---- word shares (used when presence has too little variation) ----
    share_cols = []
    for k in CATEGORIES:
        src = f"loaded_{k}_share"
        if src in df:
            df[f"share10_{k}"] = df[src].fillna(0) * 10      # per 10 percentage points
            if df[f"share10_{k}"].std() > 0:
                share_cols.append(f"share10_{k}")

    # ---- models ----
    groups = df["full_name"]
    y = df["merged"]
    X0 = build_design(df, controls, [])
    X1 = build_design(df, controls, ["z_log_file_words"])
    X2 = build_design(df, controls, ["z_log_file_words"] + modeled)
    fits = {"m0": fit_logit(X0, y, groups), "m1": fit_logit(X1, y, groups),
            "m2": fit_logit(X2, y, groups)}
    if share_cols:
        fits["m2_share"] = fit_logit(build_design(df, controls, ["z_log_file_words"] + share_cols),
                                     y, groups)

    no_codex = df["agent_c"] != "OpenAI_Codex"
    if no_codex.sum() < len(df):
        d = df[no_codex]
        fits["m2_no_codex"] = fit_logit(build_design(d, controls, ["z_log_file_words"] + modeled),
                                        d["merged"], d["full_name"])

    d = df[df["agent_c"] != "Copilot"]
    fits["m2_no_copilot"] = fit_logit(build_design(d, controls, ["z_log_file_words"] + modeled),
                                      d["merged"], d["full_name"])

    if RUN_PLACEBO:
        has_unloaded = df["unloaded_blobs"].fillna("").astype(str).str.len() > 0
        d = df[has_unloaded].copy()
        pl = [f"unloaded_{k}" for k in CATEGORIES if f"unloaded_{k}" in d
              and MIN_PREVALENCE <= d[f"unloaded_{k}"].mean() <= MAX_PREVALENCE]
        if len(d) >= 500 and d["full_name"].nunique() >= 20 and pl:
            fits["placebo_h4"] = fit_logit(build_design(d, controls, ["z_log_file_words"] + pl),
                                           d["merged"], d["full_name"])
        else:
            print(f"H4 placebo skipped: {len(d)} PRs with another agent's file present "
                  f"({d['full_name'].nunique()} repos) is too few")

    models = pd.concat([tidy(n, f) for n, f in fits.items()], ignore_index=True)
    models.round(5).to_csv(RES_DIR / "models.csv", index=False)
    pd.DataFrame([{"model": n, "n": f["n"], "repos": f["groups"], "loglik": round(f["loglik"], 2),
                   "aic": round(f["aic"], 2), "pseudo_r2": round(f["pseudo_r2"], 4),
                   "warnings": "; ".join(f["warnings"])} for n, f in fits.items()]
                 ).to_csv(RES_DIR / "model_fit.csv", index=False)
    vif = vif_table(X2)
    vif.to_csv(RES_DIR / "vif.csv", index=False)

    for n, f in fits.items():
        for w in f["warnings"]:
            print(f"WARNING ({n}): {w}")
    high = vif[(vif["vif"] > 5) & vif["term"].isin(modeled + ["z_log_file_words"])]
    if len(high):
        print("WARNING: high VIF (>5) for:", ", ".join(high["term"]))

    _cross_check(X2, y, fits["m2"], groups)

    # ---- hypotheses ----
    def get(term, prefer=("m2", "m2_share")):
        for m in prefer:
            if m not in fits:
                continue
            t = term if m == "m2" else f"share10_{term}"
            r = models[(models["model"] == m) & (models["term"] == t)]
            if len(r):
                return m, r.iloc[0]
        return None, None

    def describe(term):
        m, r = get(term)
        if r is None:
            return f"{LABELS[term]}: not estimable", None
        unit = "presence" if m == "m2" else "per +10 pp word share"
        return (f"{LABELS[term]} ({unit}, {m}): OR {r.odds_ratio:.2f} "
                f"[{r.ci_low:.2f}, {r.ci_high:.2f}], p = {r.p:.3f}", r)

    lines = ["# Hypothesis results", "",
             f"Main sample: {fits['m2']['n']} PRs in {fits['m2']['groups']} repositories. "
             "Logistic regression, repository-clustered SEs, controls: "
             + ", ".join(c for c, _ in controls) + ".", ""]
    if excluded:
        lines += ["Categories outside 5-95% prevalence (not modeled as presence; word-share model "
                  "used where available): " + ", ".join(LABELS[k] for k in excluded), ""]

    lines.append("## H1: overview content (project structure, architecture) is not positively associated with merging")
    h1 = []
    for k in ["project_structure", "architecture"]:
        txt, r = describe(k)
        lines.append(f"- {txt}")
        if r is not None:
            h1.append(not (r.ci_low > 1))
    lines += [f"**{'Supported' if h1 and all(h1) else 'Not supported' if h1 else 'Not testable'}**", ""]

    lines.append("## H2: workflow and agent-specific rules are positively associated with merging")
    h2 = []
    for k in ["workflow", "agent_rules"]:
        txt, r = describe(k)
        lines.append(f"- {txt}")
        if r is not None:
            h2.append(r.ci_low > 1)
    verdict = ("Supported" if h2 and all(h2) else "Partially supported" if any(h2)
               else "Not supported" if h2 else "Not testable")
    lines += [f"**{verdict}**", ""]

    lines.append("## H3: the length association weakens once content categories are controlled")
    l1 = models[(models.model == "m1") & (models.term == "z_log_file_words")].iloc[0]
    l2 = models[(models.model == "m2") & (models.term == "z_log_file_words")].iloc[0]
    lines.append(f"- Length (per SD of log words), m1: OR {l1.odds_ratio:.2f} [{l1.ci_low:.2f}, "
                 f"{l1.ci_high:.2f}], p = {l1.p:.3f}")
    lines.append(f"- Length, m2 (with categories): OR {l2.odds_ratio:.2f} [{l2.ci_low:.2f}, "
                 f"{l2.ci_high:.2f}], p = {l2.p:.3f}")
    chi2, dfree, pw = wald(fits["m2"], modeled)
    lines.append(f"- Joint Wald test of the categories in m2: chi2({dfree}) = {chi2:.2f}, p = {pw:.3f}")
    weakened = abs(l2.coef) < abs(l1.coef)
    if l1.p >= 0.05:
        v3 = "Not testable as stated: length was not associated with merging in m1"
    elif weakened and l2.p >= 0.05:
        v3 = "Supported"
    elif weakened:
        v3 = "Partially supported (attenuated but still significant)"
    else:
        v3 = "Not supported"
    lines += [f"**{v3}**", ""]

    lines.append("## H4 (placebo): content of files the agent does not load is not associated with merging")
    if "placebo_h4" in fits:
        pr = models[(models.model == "placebo_h4") & models.term.str.startswith("unloaded_")]
        for _, r in pr.iterrows():
            lines.append(f"- {LABELS[r.term.replace('unloaded_', '')]} (unloaded file): OR "
                         f"{r.odds_ratio:.2f} [{r.ci_low:.2f}, {r.ci_high:.2f}], p = {r.p:.3f}")
        chi2p, dfp, pp = wald(fits["placebo_h4"], list(pr.term))
        lines.append(f"- Joint Wald test of the unloaded-file categories: chi2({dfp}) = {chi2p:.2f}, p = {pp:.3f}")
        lines.append("**" + ("Supported (no joint association)" if pp >= 0.05 else
                     "Not supported: content of files the agent does not read is jointly associated "
                     "with merging, which suggests confounding by project characteristics") + "**")
    else:
        lines.append("**Not run** (too few PRs with another agent's file present)")
    lines += ["", "Robustness: see model `m2_no_codex` in models.csv and forest_plot.png.",
              "Verdicts are mechanical (95% CI vs. 1); interpret them in the Discussion."]
    (RES_DIR / "hypotheses.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    forest_plot(models, RES_DIR / "forest_plot.png", modeled)
    print(f"\nDone. Results in {RES_DIR}")
    print("\n".join(l for l in lines if l.startswith("**") or l.startswith("## ")))


def _cross_check(X, y, fit, groups):
    """If statsmodels is installed, refit the main model with it and compare."""
    try:
        import statsmodels.api as sm
    except ImportError:
        return
    r = sm.Logit(y.astype(float), X).fit(disp=0, cov_type="cluster",
                                         cov_kwds={"groups": pd.factorize(groups)[0]})
    print("statsmodels cross-check: max |coef diff| =",
          round(float(np.max(np.abs(r.params - fit["beta"]))), 6),
          "| max |SE diff| =", round(float(np.max(np.abs(r.bse - fit["se"]))), 6))

if __name__ == "__main__":
    main()
