import pandas as pd
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
N_REPOS = 600        # how many repos to keep
SEED = 479           # fixed seed so the sample is reproducible; report it in the paper

sel = pd.read_csv(OUT / "selected_repos.csv")
prs = pd.read_csv(OUT / "prs_selected.csv")

# Stratify by each repo's dominant agent, so every agent keeps its share
dominant = prs.groupby("full_name")["agent"].agg(lambda s: s.value_counts().idxmax())
sel["dominant_agent"] = sel["full_name"].map(dominant)
frac = min(1, N_REPOS / len(sel))
sample = sel.groupby("dominant_agent").sample(frac=frac, random_state=SEED)

sample.to_csv(OUT / "sampled_repos.csv", index=False)
prs[prs["full_name"].isin(sample["full_name"])].to_csv(OUT / "prs_sampled.csv", index=False)

print(f"Sampled {len(sample)} of {len(sel)} repos")
print(pd.DataFrame({"all": sel["dominant_agent"].value_counts(),
                    "sample": sample["dominant_agent"].value_counts()}))