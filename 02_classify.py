"""Classify per-building CSVs from `01_extract.py --lga NAME --buildings`.

Adds a `storey_class` column (storey_1 / storey_2 / storey_3_plus / height_unknown)
based on each building's median height, writes <input>_classified.csv and prints counts.

    python 02_classify.py buildings_Ikeja_XXXX.csv [more.csv ...]
"""
import sys

import pandas as pd

from config import CLASS_LABELS, CUT_1_TO_2, CUT_2_TO_3, UNKNOWN_LABEL


def classify(median):
    if pd.isna(median) or median <= 0:
        return UNKNOWN_LABEL
    if median < CUT_1_TO_2:
        return CLASS_LABELS[0]
    if median < CUT_2_TO_3:
        return CLASS_LABELS[1]
    return CLASS_LABELS[2]


def main(paths):
    if not paths:
        raise SystemExit(__doc__)

    for path in paths:
        df = pd.read_csv(path)
        if "median" not in df.columns:
            print(f"Skipping {path}: no 'median' column (is this a buildings_*.csv export?)")
            continue

        df["median"] = pd.to_numeric(df["median"], errors="coerce")
        df["storey_class"] = df["median"].map(classify)

        out = path[:-4] + "_classified.csv" if path.lower().endswith(".csv") else path + "_classified.csv"
        df.to_csv(out, index=False)

        counts = df["storey_class"].value_counts().reindex(
            CLASS_LABELS + [UNKNOWN_LABEL], fill_value=0
        )
        print(f"\n{path}  ->  {out}")
        print(f"total_buildings  {len(df)}")
        print(counts.to_string())


if __name__ == "__main__":
    main(sys.argv[1:])
