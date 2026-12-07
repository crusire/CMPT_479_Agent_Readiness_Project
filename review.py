import pandas as pd
d = pd.read_csv("out/disagreements.csv")
s = pd.read_csv("out/labeling_sheet.csv", encoding="utf-8-sig")
m = d.merge(s[["text_hash", "text"]], on="text_hash")
for cat in ["evolution", "agent_rules", "project_structure"]:
    h = m["human"].fillna("").str.contains(cat)
    l = m["llm"].fillna("").str.contains(cat)
    rows = m[h != l]
    print(f"\n===== {cat}: {len(rows)} disagreements =====")
    for _, r in rows.iterrows():
        print(f"[human: {r['human']} | llm: {r['llm']}] {r['heading']}\n{str(r['text'])[:300]}\n")
        