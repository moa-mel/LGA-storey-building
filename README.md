# LGA storey building counts

Counts buildings in each Nigerian LGA and classifies them as **1 storey**, **2 storey** or **3+ storey (high rise)**.

## How it works

- **Buildings:** footprints from [Google Open Buildings v3](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings_v3_polygons), keeping those with confidence ≥ 0.75.
- **Height:** the median of [Open Buildings Temporal](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings-temporal_v1) `building_height` under each footprint, from the latest imagery available (2023 at most).
- **Storeys:** under 4.5 m is 1 storey, 4.5–7.5 m is 2 storey, 7.5 m and up is 3+. These cut-offs are provisional; they're set in [config.py](config.py).
- **LGA boundaries:** geoBoundaries ADM2.

Earth Engine does all the counting and returns only the totals, so the default mode needs no Drive export.

## Setup

```
pip install -r requirements.txt
earthengine authenticate
```

Create a `.env` file containing `CLOUD_PROJECT=your-gcp-project-id`.

## Usage

```
python 01_extract.py --list                       # valid LGA names
python 01_extract.py --lga "Lagos Island" Ikeja   # counts printed and saved to results/lga_summary.csv
python 01_extract.py --all                        # every LGA; resumable, skips finished ones
python 03_merge_summaries.py                      # results/nigeria_lga_summary.csv + nigeria_state_summary.csv
```

`--workers N` sets how many LGAs are computed in parallel (default 4).

### Fallbacks that use Drive exports

- **LGAs too big for a direct request:** `python 01_extract.py --lga NAME --export`. Any LGAs that fail are listed in `results/failed_lgas.txt`. Download the CSV and pass it to `03_merge_summaries.py` along with `results/lga_summary.csv`.
- **One row per building:** `python 01_extract.py --lga NAME --buildings`, then `python 02_classify.py buildings_<LGA>_<ID>.csv`.

## Known limitations

- **Rough heights:** they're estimated from 10 m Sentinel-2 imagery. Check the storey cut-offs against labelled local buildings before relying on the class splits.
- **Boundary double counting:** a building that crosses an LGA boundary is counted in both LGAs.
