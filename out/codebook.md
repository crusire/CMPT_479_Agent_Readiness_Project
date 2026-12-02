# Codebook: context-file content categories

Source: Chondamrongkul et al. [2]. Definitions and examples are quoted from the paper.

Unit of analysis: one section of a context file (text under one markdown heading).
Mark 1 for every category the section contains, 0 otherwise. If none apply, leave all six at 0.

## Categories

**Coding Style**: naming conventions, formatting rules, import order.
Example: "Use camelCase for variables and PascalCase for types."

**Project Structure**: directory layout, key files, module roles.
Example: "Source lives in src/, tests mirror source in tests/."

**Workflow & Process**: commit format, PR rules, test requirements, CI commands.
Example: "All PRs require a linked issue; squash-merge only."

**Architecture**: module dependencies, design patterns, system integration points.
Example: "The bus decouples services; never import across bounded contexts."

**Evolution Context**: project phase, complexity trends, law compliance status, churn trajectory, technical debt, refactoring plans.
Example: "This project is in active growth. Complexity has increased 40% in six months."

**Agent-Specific Rules**: plan mode, sub-agent strategy, tool constraints.
Example: "Always run make lint before proposing a commit."

## Boundary rule from the paper

Categories are not mutually exclusive; a manifest section may receive multiple labels. Evolution Context is distinguished from Architecture by its temporal dimension: Architecture describes static structure (module dependencies, design patterns, integration points), whereas Evolution Context describes how the system has changed or is expected to change (growth phase, complexity trajectory, accrued technical debt). For example, "the auth module uses OAuth 2.0" is Architecture; "the auth module has grown 40 % in LOC over six months and is under active refactoring" is Evolution Context.

## Decision rules added by this study

1. Instructions telling the agent how to behave ("always", "never", "before you commit, run X", tool or permission limits, planning steps) are Agent-Specific Rules, following the paper's Table I example. Descriptions of the project's own process (commit format, PR rules, how CI runs, how tests are run) are Workflow & Process. A section can be both.
2. A list of build, run or test commands is Workflow & Process.
3. A list of the technology stack (languages, frameworks, databases, services) is Architecture.
4. Text that only says what the product is or does, with no structure, process or rules, gets no label ("none").
5. Label by the section's content, not its heading.
