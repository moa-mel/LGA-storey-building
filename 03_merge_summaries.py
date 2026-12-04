"""Build national LGA and state tables from LGA summaries.

Accepts any mix of CSV files and folders (folders are searched for *.csv).
Works with results/lga_summary.csv from direct mode and with summary CSVs
exported to Google Drive by `01_extract.py --export`.

    python 03_merge_summaries.py                       # uses results/lga_summary.csv
    python 03_merge_summaries.py results/lga_summary.csv downloads/
"""
import glob
import os
import sys

import pandas as pd

from config import SUMMARY_FIELDS

EXPECTED_LGAS = 772  # LGAs in geoBoundaries ADM2 (Nigeria officially has 774)
DEFAULT_INPUT = os.path.join("results", "lga_summary.csv")
OUTPUT_DIR = "results"
COUNT_COLUMNS = ["total_buildings", "height_unknown", "storey_1", "storey_2", "storey_3_plus"]


def collect_files(paths):
    files = []
    for path in paths:
        if os.path.isdir(path):
            files.extend(sorted(glob.glob(os.path.join(path, "*.csv"))))
        elif os.path.isfile(path):
            files.append(path)
        else:
            print(f"Not found, skipping: {path}")
    # Never read our own outputs back in.
    return [f for f in files if not os.path.basename(f).startswith("nigeria_")]


def main(paths):
    files = collect_files(paths or [DEFAULT_INPUT])
    if not files:
        raise SystemExit("No input CSV files found.")

    frames = []
    for path in files:
        try:
            current = pd.read_csv(path)
        except Exception as exc:
            print(f"Could not read {path}: {exc}")
            continue
        missing = [c for c in SUMMARY_FIELDS if c not in current.columns]
        if missing:
            print(f"Skipping {path}. Missing columns: {', '.join(missing)}")
            continue
        frames.append(current[SUMMARY_FIELDS])

    if not frames:
        raise SystemExit("No valid summary CSV files were found.")

    df = pd.concat(frames, ignore_index=True)
    for column in ["lga", "state", "shapeID"]:
        df[column] = df[column].astype("string").str.strip()
    for column in COUNT_COLUMNS:
        df[column] = pd.to_numeric(df[column], errors="coerce").fillna(0).astype("int64")

    duplicates = df.duplicated(subset=["shapeID"], keep="last")
    if duplicates.any():
        print(f"Note: {int(duplicates.sum())} duplicate LGA rows; keeping the latest of each.")
        df = df.loc[~duplicates]

    df = df.sort_values(["state", "lga"]).reset_index(drop=True)
    state_summary = df.groupby("state", dropna=False)[COUNT_COLUMNS].sum().reset_index()

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    lga_out = os.path.join(OUTPUT_DIR, "nigeria_lga_summary.csv")
    state_out = os.path.join(OUTPUT_DIR, "nigeria_state_summary.csv")
    df.to_csv(lga_out, index=False)
    state_summary.to_csv(state_out, index=False)

    print(f"LGA records: {len(df)} (expected {EXPECTED_LGAS})")
    if len(df) != EXPECTED_LGAS:
        print("Warning: LGA count differs from expected. Some LGAs may be missing or failed.")

    print("\nNational totals:")
    print(df[COUNT_COLUMNS].sum().to_string())
    print("\nState totals:")
    print(state_summary.to_string(index=False))
    print(f"\nFiles created:\n  {lga_out}\n  {state_out}")


if __name__ == "__main__":
    main(sys.argv[1:])
