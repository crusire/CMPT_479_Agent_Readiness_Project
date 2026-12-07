# Hypothesis results

Main sample: 35446 PRs in 551 repositories. Logistic regression, repository-clustered SEs, controls: agent_c, quarter, has_tests, has_ci, z_log_stars, language_c, z_log_pr_lines.

## H1: overview content (project structure, architecture) is not positively associated with merging
- Project Structure (presence, m2): OR 1.20 [0.82, 1.76], p = 0.345
- Architecture (presence, m2): OR 0.89 [0.66, 1.20], p = 0.434
**Supported**

## H2: workflow and agent-specific rules are positively associated with merging
- Workflow & Process (presence, m2): OR 0.86 [0.50, 1.48], p = 0.587
- Agent-Specific Rules (presence, m2): OR 0.85 [0.65, 1.13], p = 0.270
**Not supported**

## H3: the length association weakens once content categories are controlled
- Length (per SD of log words), m1: OR 0.95 [0.85, 1.08], p = 0.447
- Length, m2 (with categories): OR 0.99 [0.75, 1.31], p = 0.940
- Joint Wald test of the categories in m2: chi2(6) = 10.76, p = 0.096
**Not testable as stated: length was not associated with merging in m1**

## H4 (placebo): content of files the agent does not load is not associated with merging
- Coding Style (unloaded file): OR 0.82 [0.57, 1.18], p = 0.295
- Project Structure (unloaded file): OR 1.93 [1.18, 3.16], p = 0.008
- Workflow & Process (unloaded file): OR 0.49 [0.31, 0.78], p = 0.003
- Architecture (unloaded file): OR 1.26 [0.86, 1.84], p = 0.237
- Evolution Context (unloaded file): OR 0.63 [0.47, 0.87], p = 0.004
- Agent-Specific Rules (unloaded file): OR 0.90 [0.69, 1.19], p = 0.465
- Joint Wald test of the unloaded-file categories: chi2(6) = 18.85, p = 0.004
**Not supported: content of files the agent does not read is jointly associated with merging, which suggests confounding by project characteristics**

Robustness: see model `m2_no_codex` in models.csv and forest_plot.png.
Verdicts are mechanical (95% CI vs. 1); interpret them in the Discussion.
