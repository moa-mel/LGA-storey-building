import glob
import os
import sys

import pandas as pd

EXPECTED_LGAS = 774

REQUIRED_COLUMNS = [
    "lga",
    "state",
    "shapeID",
    "total_buildings",
    "height_unknown",
    "storey_1",
    "storey_2",
    "storey_3_plus"
]

COUNT_COLUMNS = [
    "total_buildings",
    "height_unknown",
    "storey_1",
    "storey_2",
    "storey_3_plus"
]

folder = sys.argv[1] if len(sys.argv) > 1 else "."

if not os.path.isdir(folder):
    raise SystemExit(f"Folder not found: {folder}")

files = sorted(
    glob.glob(os.path.join(folder, "summary_*.csv"))
)

if not files:
    raise SystemExit(
        "No summary_*.csv files found in " + folder
    )

frames = []

for file_path in files:
    try:
        current = pd.read_csv(file_path)
    except Exception as exc:
        print(f"Could not read {file_path}: {exc}")
        continue

    missing_columns = [
        column for column in REQUIRED_COLUMNS
        if column not in current.columns
    ]

    if missing_columns:
        print(
            f"Skipping {file_path}. Missing columns: "
            + ", ".join(missing_columns)
        )
        continue

    frames.append(current[REQUIRED_COLUMNS])

if not frames:
    raise SystemExit("No valid summary CSV files were found.")

df = pd.concat(frames, ignore_index=True)

# Normalize text fields.
df["lga"] = df["lga"].astype("string").str.strip()
df["state"] = df["state"].astype("string").str.strip()
df["shapeID"] = df["shapeID"].astype("string").str.strip()

# Convert count columns to numeric.
for column in COUNT_COLUMNS:
    df[column] = pd.to_numeric(
        df[column], errors="coerce"
    ).fillna(0).astype("int64")

# Detect duplicates using the LGA identity fields.
duplicate_mask = df.duplicated(
    subset=["state", "lga", "shapeID"],
    keep="first"
)

duplicate_count = int(duplicate_mask.sum())

if duplicate_count:
    print(
        f"Warning: found {duplicate_count} duplicate LGA records. "
        "Keeping the first occurrence of each."
    )
    df = df.loc[~duplicate_mask].copy()

df = (
    df.sort_values(["state", "lga"])
    .reset_index(drop=True)
)

# Save LGA-level national table.
lga_output = "nigeria_lga_summary.csv"
df.to_csv(lga_output, index=False)

# Aggregate LGA summaries into state-level totals.
state_summary = (
    df.groupby("state", dropna=False)[COUNT_COLUMNS]
    .sum()
    .reset_index()
    .sort_values("state")
)

state_output = "nigeria_state_summary.csv"
state_summary.to_csv(state_output, index=False)

print("\nMerge completed.")
print("LGA records:", len(df))
print("Expected LGA count:", EXPECTED_LGAS)

if len(df) != EXPECTED_LGAS:
    print(
        "Warning: the number of records does not match "
        f"the expected {EXPECTED_LGAS} LGAs. "
        "Check for missing or duplicate exports."
    )
else:
    print("LGA record count matches the expected count.")

print("\nNational totals:")
print(df[COUNT_COLUMNS].sum().to_string())

print("\nState-level totals:")
print(state_summary.to_string(index=False))

print("\nFiles created:")
print(lga_output)
print(state_output)
