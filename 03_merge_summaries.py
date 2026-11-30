"""Step 3: merge the per-LGA summary files from `01_extract.py --all` into one national table.

    pip install pandas
    python 03_merge_summaries.py FOLDER_WITH_summary_CSVs
"""
import glob
import os
import sys
import pandas as pd

folder = sys.argv[1] if len(sys.argv) > 1 else "."
files = sorted(glob.glob(os.path.join(folder, "summary_*.csv")))
if not files:
    raise SystemExit("No summary_*.csv files found in " + folder)

df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
df = df.drop_duplicates(subset="shapeID").sort_values(["state", "lga"]).reset_index(drop=True)
df.to_csv("nigeria_lga_summary.csv", index=False)

print("LGAs merged:", len(df), "(Nigeria has 774)")
cols = ["total_buildings", "no_height_value", "storey_1", "storey_2", "storey_3_plus"]
print("\nNational totals:")
print(df[cols].sum().to_string())
print("\nBy state:")
print(df.groupby("state")[cols].sum().to_string())
