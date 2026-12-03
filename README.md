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
python 01_extract.py --state Lagos                # every LGA in a state + state totals (skips saved; --refresh to redo)
python 01_extract.py --all                        # every LGA; resumable, skips finished ones
python 03_merge_summaries.py                      # results/nigeria_lga_summary.csv + nigeria_state_summary.csv
```

### Import LGA Summary Data into the Database

After generating the national LGA summary CSV files, run the following command to import the LGA and state summary data into PostgreSQL:

```bash
python import_summaries.py
```

The script reads:

- `results/lga_index.json` – LGA and state metadata.
- `results/nigeria_lga_summary.csv` – Building and storey-count summaries.

It populates the following database tables:

- `states` – State records.
- `lga_summaries` – LGA building totals and storey classifications.

**Run this command again whenever you update or regenerate the national summary CSV files** to update the database with the latest data.

Successful execution displays the number of states, total LGAs, LGAs with summaries, and LGAs without summaries.

`--workers N` sets how many LGAs are computed in parallel (default 4).

### API: one state or LGA on demand

```bash
python -m uvicorn api:app --port 8000 --reload        # docs at http://localhost:8000/docs
```

| Endpoint | Returns |
|---|---|
| `GET /states` | States with their IDs and how many LGAs each has |
| `GET /states/{state}/lgas` | LGAs in a state, with counts where already saved (no computing) |
| `GET /states/{state}/summary` | Totals for a state; computes any missing LGAs, which can take minutes |
| `GET /states/{state}/lgas/{lga}` | One LGA |
| `GET /lgas/{lga_id}` | One LGA by its geoBoundaries shapeID |

`{state}` and `{lga}` accept either an ID or a name, e.g. `/states/Lagos/lgas/Ikeja`. Saved results in `results/lga_summary.csv` come back instantly. Anything not yet saved is computed in Earth Engine, saved and then returned, so `01_extract.py --all` and the API share the same cache. Add `?refresh=true` to recompute.

The first time the API starts, it builds `results/lga_index.json`, which maps each LGA to its state. This is a single Earth Engine call.

### Fallbacks that use Drive exports

- **LGAs too big for a direct request:** `python 01_extract.py --lga NAME --export`. Any LGAs that fail are listed in `results/failed_lgas.txt`. Download the CSV and pass it to `03_merge_summaries.py` along with `results/lga_summary.csv`.
- **One row per building:** `python 01_extract.py --lga NAME --buildings`, then `python 02_classify.py buildings_<LGA>_<ID>.csv`.

## Known limitations

- **Rough heights:** they're estimated from 10 m Sentinel-2 imagery. Check the storey cut-offs against labelled local buildings before relying on the class splits.
- **Boundary double counting:** a building that crosses an LGA boundary is counted in both LGAs.
