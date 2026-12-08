# What Makes an Effective AGENTS.md?

**Context-file content and the acceptance of AI coding agents' pull requests**

This repository contains the data pipeline and analysis for an empirical study of repository-level context files (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursorrules`). We ask whether the *kind* of instructions in these files is associated with whether pull requests (PRs) opened by AI coding agents get merged in real projects.

> Vincent Isaiah Wei, Kevin Le, Mark Vu · CMPT 479, Simon Fraser University · December 2026

---

## Summary of findings

We linked **35,446 agentic PRs from 551 GitHub repositories** to the exact context-file version each agent loaded when the PR was opened. We classified that file's content into six categories ([Chondamrongkul et al.](#references)) with an LLM validated against human labels, then modeled merge outcomes with logistic regression, using standard errors clustered by repository.

- **No content category was positively associated with merging.** The six categories were not jointly significant (Wald χ²(6) = 10.76, p = 0.096).
- **File length was not associated with merging** (OR 0.95 per SD, 95% CI [0.85, 1.08]).
- **Evolution context was negatively associated** (OR 0.68 [0.51, 0.92], p = 0.011). However, this does not survive Bonferroni correction, the category could not be validated against hand labels (κ = 0.000), and the same pattern appears in files the agent never reads, so it most likely reflects the project rather than the instructions
- **The placebo test failed:** content of files an agent does *not* load still predicted merging (p = 0.004). File content therefore tracks project characteristics, so all results should be read as associations, not causal effects.
- **Lab vs. field:** our results agree with laboratory evidence that repository overviews don't help agents, but don't support the suggestion that workflow or constraint instructions improve outcomes.

| Category | Share of PRs whose loaded file contains it | Odds ratio for merge [95% CI] |
|---|---|---|
| Workflow & Process | 84.9% | 0.86 [0.50, 1.48] |
| Project Structure | 78.6% | 1.20 [0.82, 1.76] |
| Agent-Specific Rules | 71.6% | 0.85 [0.65, 1.13] |
| Coding Style | 69.7% | 1.34 [0.93, 1.93] |
| Architecture | 68.6% | 0.89 [0.66, 1.20] |
| Evolution Context | 15.7% | 0.68 [0.51, 0.92] |

---

## Pipeline overview

```
AIDev (Hugging Face)
   │  select_repos.py         filter repos, clone them, find context-file history
   ▼
selected repositories ──► sample_repos.py         stratified random sample by agent
   │
   ▼
match_PR_to_context.py        link each PR to the context-file version its agent saw
   │  (retry_versions.py)     re-download any file versions that failed
   ▼
classify_sections.py split     split files into sections; create codebook + labeling sheet
                     validate  compare LLM labels with hand labels (Cohen's κ)
                     classify  label every unique section with the LLM
                     join      attach category flags to each PR
   │
   ▼
analyze.py                     controls, regression models, robustness, placebo, tables, plot
```

| Step | Script | Main outputs (in `out/`) |
|---|---|---|
| 1. Select repositories | `select_repos.py` | `funnel.csv`, `candidate_repos.csv`, `selected_repos.csv`, `prs_selected.csv`, `context_file_history.csv`, `clone_failures.csv` |
| 2. Sample | `sample_repos.py` | `sampled_repos.csv`, `prs_sampled.csv` |
| 3. Link PRs to file versions | `match_PR_to_context.py` | `prs_versions.csv`, `versions.csv`, `versions/<blob>.txt`, `match_failures.csv` |
| 3b. Retry failed downloads | `retry_versions.py` | updates `versions/` and `versions.csv` |
| 4. Classify content | `classify_sections.py` | `sections.csv`, `codebook.md`, `labeling_sheet.csv`, `llm_labels.jsonl`, `kappa.csv`, `disagreements.csv`, `version_categories.csv`, `analysis_dataset.csv` |
| 5. Analyze | `analyze.py` | `analysis/descriptives.csv`, `models.csv`, `model_fit.csv`, `vif.csv`, `correlations.csv`, `hypotheses.md`, `forest_plot.png` |

`review.py` is an optional helper that prints the hand-vs-LLM label disagreements with their text, for refining the codebook.

---

## Requirements

- **Python 3.9+** (developed on 3.11)
- **git** on your `PATH`
- Python packages:

  ```bash
  pip install pandas pyarrow huggingface_hub numpy scipy matplotlib anthropic
  ```

  - `anthropic` is only needed for the classification step. Use `openai` instead if you switch providers.
  - `statsmodels` is optional. If it's installed, `analyze.py` cross-checks its model against it.
- **An LLM API key** for classification. By default the script uses Anthropic (`ANTHROPIC_API_KEY`). Labeling about 22,500 sections with Claude Haiku 5.5 cost a few dollars.
- **Disk and time:** cloning about 4,600 repositories (blobless, shallow) takes several hours and a few tens of GB. The other steps take minutes to a few hours.

---

## Reproducing the study

Run every script from the project folder. All paths are resolved relative to the scripts, so `out/` and `repos/` are created alongside them.

### 1. Select repositories

```bash
python select_repos.py
```

The script runs in stages, controlled by flags at the top of the file:

1. **`CHECK_COLUMNS_ONLY = True`:** loads AIDev and checks that the configured column names exist, then stops.
2. **`STOP_BEFORE_CLONING = True`:** applies the metadata filters (closed PRs, non-fork, star threshold, ≥10 closed agentic PRs), writes `candidate_repos.csv`, prints the candidate count, and stops.
3. **Both `False`:** clones the candidates and reads each repository's context-file history. It then keeps repositories that have a context file and ≥10 PRs opened after it was created.

Key settings:

| Setting | Value used | Purpose |
|---|---|---|
| `PR_FILE`, `REPO_FILE` | `hf://datasets/hao-li/AIDev/...` | Read AIDev straight from Hugging Face (or set local file names) |
| `MIN_STARS` | 100 for cloning, then 500 | Popularity threshold |
| `MIN_CLOSED_PRS_FIRST_CUT` | 10 | Loose cut before cloning |
| `MIN_PRS_AFTER_FILE` | 10 | PRs opened while a context file existed |
| `SHALLOW_SINCE` | `2024-06-01` | Clone only recent history (precedes all agentic PRs) |
| `PARALLEL_CLONES` | 8 | Concurrent clones |
| `CLONE_TIMEOUT_SEC` | 1800 | Per-repository clone timeout |

Rerunning is safe. Repositories that are already cloned are skipped, and partial clones left by a timeout or interruption are deleted and retried.

### 2. Sample repositories

```bash
python sample_repos.py
```

Draws a random sample of `N_REPOS` (we used 600, which gave 601) from `selected_repos.csv`. The sample is stratified by each repository's predominant agent, with `SEED = 479`. It writes `prs_sampled.csv` for the next step.

### 3. Link PRs to context-file versions

```bash
python match_PR_to_context.py
```

For each PR, the script:
1. finds the last commit on the default branch (first-parent history) at or before the PR's creation time;
2. reads the file tree at that commit;
3. records which context files existed (by content hash), whether the repository had tests and CI, and which file the PR's agent loads (`AGENT_LOADS`).

Each unique file version is downloaded once into `out/versions/`.

Agent-to-file mapping used:

| Agent | File |
|---|---|
| OpenAI Codex | `AGENTS.md` |
| Google Jules | `AGENTS.md` |
| Claude Code | `CLAUDE.md` |
| GitHub Copilot | `.github/copilot-instructions.md` |
| Cursor | `.cursorrules` (excluded from analysis: own file found for only 5% of PRs) |
| Devin | `AGENTS.md` (excluded from analysis: own file found for only 7% of PRs) |

If any file versions failed to download, run:

```bash
python retry_versions.py
```

### 4. Classify content

```bash
python classify_sections.py split      # sections, codebook.md, labeling_sheet.csv
# hand-label out/labeling_sheet.csv (1/0 per category), save it back as CSV
python classify_sections.py validate   # per-category Cohen's κ vs. hand labels
python classify_sections.py classify   # label all unique sections (resumable)
python classify_sections.py join       # out/analysis_dataset.csv
```

- **Splitting:** files are split at markdown headings, ignoring headings inside code blocks. Identical sections across versions are labeled only once (72,235 sections → 22,537 unique).
- **Codebook:** the six category definitions and examples are quoted from Chondamrongkul et al. The `ADDED_RULES` list in the script holds this study's decision rules for borderline cases.
- **LLM settings:** `LLM_PROVIDER` and `LLM_MODEL` (default `anthropic` / `claude-haiku-5-5`). Sections are sent 10 per request, and labels are cached in `llm_labels.jsonl`.
- **Delete `out/llm_labels.jsonl` whenever you change the rules,** or old labels will be reused.
- **Hand-labeling tip:** import the CSV into Google Sheets with "convert text to numbers" turned off, or use Excel's Data → From Text/CSV, so the `text_hash` column isn't converted to numbers.

Set your API key in the same terminal before `validate` and `classify`:

```bash
# macOS / Linux
export ANTHROPIC_API_KEY=sk-ant-...
# Windows PowerShell
$env:ANTHROPIC_API_KEY="sk-ant-..."
```

### 5. Analyze

```bash
python analyze.py
```

The script:
- **Adds controls** from AIDev: repository stars and language, and PR size from the commit details.
- **Fits the models:** logistic regressions with CR1 repository-clustered standard errors.
  - `m0`: controls only
  - `m1`: controls + file length
  - `m2`: m1 + the six category indicators
  - `m2_no_codex`: robustness check without Codex PRs
  - `placebo_h4`: content of files the agent does not load, Claude Code and Codex PRs only
- **Writes** the tables, `hypotheses.md` and `forest_plot.png` to `out/analysis/`.

Odds ratios for continuous predictors are per standard deviation. Calendar quarters with fewer than 100 PRs are merged into the nearest quarter, and languages with fewer than 100 PRs are grouped as "Other". The model is implemented in numpy; if `statsmodels` is installed, the script prints a cross-check, which matched exactly in our run.

---

## Data

- **Source:** [AIDev](https://huggingface.co/datasets/hao-li/AIDev) (Li, Zhang & Hassan, MSR 2026). The snapshot we used has 7,685,281 agentic PRs across 957,209 repositories and six agents. It is much larger than the published version (932,791 PRs, cutoff August 2025).
- **Not included in this repository:** the AIDev data, the cloned repositories (`repos/`) and the generated `out/` folder. They are large and can be regenerated with the scripts above. A suggested `.gitignore`:

  ```
  repos/
  out/
  *.parquet
  .env
  ```

- **Selection funnel:**

  | Step | Repositories | PRs |
  |---|---|---|
  | AIDev snapshot | 957,209 | 7,685,281 |
  | Closed PRs, non-fork, ≥100 stars, ≥10 closed agentic PRs (cloned) | 4,611 | |
  | ≥500 stars, context file, ≥10 PRs after it | 1,514 | |
  | Stratified random sample | 601 | 59,969 |
  | Main analysis (agent's own file present; Cursor and Devin excluded) | 551 | 35,446 |

---

## Label validation

The team hand-labeled 100 random sections.

| Category | κ, round 1 | κ, round 2 |
|---|---|---|
| Coding Style | 0.875 | 0.875 |
| Workflow & Process | 0.860 | 0.920 |
| Architecture | 0.741 | 0.658 |
| Project Structure | 0.664 | 0.757 |
| Agent-Specific Rules | 0.482 | 0.543 |
| Evolution Context | 0.000 | 0.000 |
| **Mean** | **0.604** | **0.626** |

Round 2 used labels corrected against the codebook after round 1 revealed one annotator's errors. Corrections were made after seeing the LLM's round-1 labels, which may inflate round-2 agreement. Evolution context could not be validated: the hand labels marked 4 of 100 sections as evolution context and the classifier marked none.

---

## Limitations

- **Observational design:** results are associations, not causal effects, and the failed placebo test indicates confounding by project characteristics.
- **Outcome:** merge status is a proxy for quality, and self-merges cannot be identified because AIDev records no merger.
- **Labels:** labels come from a single LLM run, validated on 100 sections; hand-label corrections were made after seeing the LLM's labels, and evolution context could not be validated (κ = 0.000).
- **Missing control:** task type was not available in the AIDev snapshot.
- **Copilot mapping:** Copilot's coding agent also reads `AGENTS.md` and `CLAUDE.md`, so its loaded content is understated.
- **Scope:** only repositories with ≥500 stars, root-level context files and the default branch were analyzed. The sample is weighted toward Claude Code (54% of repositories).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `FileNotFoundError: all_pull_request.parquet` | Use the `hf://` paths (with `huggingface_hub` installed) or put the parquet files next to the script |
| `ArrowMemoryError` when loading AIDev | The scripts load only the needed columns; make sure you're on the current version |
| `UnicodeDecodeError` / `UnicodeEncodeError` on Windows | The scripts read git output as UTF-8; for printing to a file, run `python -X utf8 script.py > out.txt` |
| `Could not resolve authentication method` | Set `ANTHROPIC_API_KEY` in the same terminal you run the script from |
| Cloning seems stuck | Large repositories can take minutes; progress prints every 25 clones |
| Separation warning in `analyze.py` | A control level has all-merged or all-rejected PRs; merge that level into a neighbour or "Other" |

---

## References

- N. Chondamrongkul, W. Rueangsirarak, and P. Jakkaew, "Evolution Context Gap: An Empirical Study of Agent Manifests," JCSSE 2026.
- T. Gloaguen, N. Mündler, M. Müller, V. Raychev, and M. Vechev, "Evaluating AGENTS.md: Are Repository-Level Context Files Helpful for Coding Agents?" ICLR 2026.
- A. Arabat and M. Sayagh, "Toward Instructions-as-Code: Understanding the Impact of Instruction Files on Agentic Pull Requests," MSR 2026.
- H. Li, H. Zhang, and A. E. Hassan, "AIDev: Studying AI Coding Agents on GitHub," MSR 2026.

## Citation

If you use this code, please cite:

```bibtex
@misc{agentsmd2026,
  title        = {What Makes an Effective AGENTS.md? Context-File Content and the Acceptance of Agentic Pull Requests},
  author       = {Wei, Vincent Isaiah and Le, Kevin and Vu, Mark},
  year         = {2026},
  note         = {CMPT 479 course project, Simon Fraser University},
  howpublished = {\url{https://github.com/crusire/CMPT_479_Agent_Readiness_Project}}
}
```

## License

The code in this repository is released under the [MIT License](LICENSE).

This license covers only the scripts written for this project. It does not cover the AIDev dataset, which is distributed under its own terms (see the [dataset card](https://huggingface.co/datasets/hao-li/AIDev)), or the context files from the studied repositories, which belong to their original authors and are not redistributed here.
