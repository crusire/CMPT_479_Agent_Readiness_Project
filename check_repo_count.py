import pandas as pd
sel  = pd.read_csv("out/selected_repos.csv")
hist = pd.read_csv("out/context_file_history.csv", parse_dates=["committed_at"])
hist = hist[hist["full_name"].isin(sel["full_name"])]

print("Selected repos:", len(sel), "| with baseline:", sel["has_baseline"].sum())
print("PRs after file, median per repo:", sel["prs_after"].median())

first = hist.groupby("full_name")["committed_at"].min()
print("First context-file dates:\n", first.describe())
print("Share of repos whose first date is in June 2024 (the clone cutoff):",
      round((first < "2024-07-01").mean(), 3))

print("Which files repos have:\n", hist.groupby("path")["full_name"].nunique())
print("Commits touching context files (upper bound on versions):", hist["sha"].nunique())