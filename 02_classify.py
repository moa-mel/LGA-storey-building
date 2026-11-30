"""Step 2: classify buildings (1 storey / 2 storey / 3+) and build a hand-labeling sample.

    pip install pandas
    python 02_classify.py buildings_Agege_123456.csv

Outputs (named after the input file):
    <name>_classified.csv     every building with its class
    <name>_label_sample.csv   ~200 buildings to label by hand (fill in 'your_label')
"""
import os
import sys
import pandas as pd

CUT_1_TO_2 = 4.5    # metres: provisional cutoffs, adjust after labeling
CUT_2_TO_3 = 7.5
SAMPLE_PER_CLASS = 70
SEED = 42

if len(sys.argv) < 2:
    raise SystemExit("usage: python 02_classify.py <buildings csv>")
path = sys.argv[1]
stem = os.path.splitext(os.path.basename(path))[0]
df = pd.read_csv(path)

print("Total buildings:", len(df))
print("Buildings with no height value:", df["median"].isna().sum())
df = df.dropna(subset=["median"]).copy()

df["class"] = pd.cut(df["median"], [-1, CUT_1_TO_2, CUT_2_TO_3, 1000],
                     labels=["1 storey", "2 storey", "3+"])
print("\nClass totals:")
print(df["class"].value_counts().reindex(["1 storey", "2 storey", "3+"]))
print("\nHeight summary (m):")
print(df["median"].describe())

df.to_csv(stem + "_classified.csv", index=False)

parts = []
for cls, g in df.groupby("class", observed=True):
    parts.append(g.sample(min(len(g), SAMPLE_PER_CLASS), random_state=SEED))
sample = pd.concat(parts).sample(frac=1, random_state=SEED).reset_index(drop=True)
sample["map_link"] = sample.apply(
    lambda r: "https://www.google.com/maps/@?api=1&map_action=map&center=%f,%f&zoom=20&basemap=satellite"
              % (r["latitude"], r["longitude"]), axis=1)
sample["your_label"] = ""    # type 1, 2 or 3 after looking at the building
sample.to_csv(stem + "_label_sample.csv", index=False)
print("\nWrote %s_classified.csv and %s_label_sample.csv (%d rows)" % (stem, stem, len(sample)))
