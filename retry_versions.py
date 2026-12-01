import subprocess
from pathlib import Path
import pandas as pd

# Final script of phase 2, 

D = Path(__file__).resolve().parent
vdir = D / "out" / "versions"
v = pd.read_csv(D / "out" / "versions.csv")

todo = v[~v["blob"].map(lambda b: (vdir / f"{b}.txt").exists())]
print(f"Retrying {len(todo)} versions...")
for i, (name, blob) in enumerate(zip(todo["full_name"], todo["blob"]), 1):
    repo = D / "repos" / name.replace("/", "__")
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "-p", blob], capture_output=True)
    if r.returncode == 0:
        (vdir / f"{blob}.txt").write_text(r.stdout.decode("utf-8", "replace"), encoding="utf-8")
    if i % 100 == 0:
        print(f"  {i}/{len(todo)}", flush=True)

def words(b):
    p = vdir / f"{b}.txt"
    return len(p.read_text(encoding="utf-8").split()) if p.exists() else None

v["word_count"] = v["blob"].map(words)
v.to_csv(D / "out" / "versions.csv", index=False)
print("Versions still without text:", v["word_count"].isna().sum(), "of", len(v))
