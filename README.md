# LGA storey building counts

Counts buildings in each Nigerian LGA and classifies them as **1 storey**, **2 storey** or **3+ storey (high rise)**. The results are stored in PostgreSQL and served through an HTTP API.

## How it works

- **Buildings:** footprints from [Google Open Buildings v3](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings_v3_polygons), keeping those with confidence ≥ 0.75.
- **Height:** the median of [Open Buildings Temporal](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings-temporal_v1) `building_height` under each footprint, from the latest imagery available (2023 at most).
- **Storeys:** under 4.5 m is 1 storey, 4.5–7.5 m is 2 storey, 7.5 m and up is 3+. These cut-offs are provisional; they're set in [config.py](config.py).
- **LGA boundaries:** geoBoundaries ADM2, which has **772** LGAs (Nigeria officially has 774). Each LGA is assigned to the state that contains its centre point.

Earth Engine does all the counting and returns only the totals, so the default mode needs no Drive export.

## How data gets to the API

```
01_extract.py   ->  results/lga_summary.csv + results/lga_index.json   (Earth Engine)
03_merge_summaries.py  ->  results/nigeria_lga_summary.csv + nigeria_state_summary.csv
import_summaries.py    ->  PostgreSQL tables: states, lga_summaries
api.py                 ->  reads PostgreSQL only
```

The API never runs Earth Engine. Newly computed LGAs show up in the API only after you run `03_merge_summaries.py` and then `import_summaries.py` again.

## Setup

```
pip install -r requirements.txt
earthengine authenticate
```

Create a `.env` file:

```
CLOUD_PROJECT=your-gcp-project-id
DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname
```

## 1. Count buildings

```
python 01_extract.py --list                       # valid LGA names
python 01_extract.py --lga "Lagos Island" Ikeja   # counts printed and saved to results/lga_summary.csv
python 01_extract.py --state Lagos                # every LGA in a state + state totals (skips saved; --refresh to redo)
python 01_extract.py --all                        # every LGA; resumable, skips finished ones
```

- `--workers N` sets how many LGAs are computed in parallel (default 4).
- Every mode except `--list` also creates `results/lga_index.json`, which maps each LGA to its state and is needed by `import_summaries.py`. It's built once with a single Earth Engine call. To rebuild it: `python 01_extract.py --index`.

## 2. Merge and import into the database

```
python 03_merge_summaries.py      # results/nigeria_lga_summary.csv + nigeria_state_summary.csv
python import_summaries.py        # loads states and lga_summaries
```

`import_summaries.py` reads `results/lga_index.json` and `results/nigeria_lga_summary.csv`. It adds every LGA to `lga_summaries`. LGAs that haven't been counted yet get empty counts, and the API reports them as missing. **Run both commands again whenever new LGAs have been counted.** It's safe to re-run: existing rows are updated.

To check the database:

```
python check_database.py
```

This is read-only. It reports row counts, missing LGAs, totals that don't add up, LGAs with no state, mismatches with the CSV, and problems in the buildings table.

## 3. API

```
python -m uvicorn api:app --port 8000 --reload        # docs at http://localhost:8000/docs
```

| Endpoint | Returns |
|---|---|
| `GET /states` | States with their IDs and how many LGAs each has |
| `GET /states/{state}/lgas` | LGAs in a state, with counts, or `null` if not counted yet |
| `GET /states/{state}/summary` | State totals plus counts per LGA; uncounted LGAs are listed under `failed` |
| `GET /states/{state}/lgas/{lga}` | One LGA |
| `GET /lgas/{lga_id}` | One LGA by its geoBoundaries shapeID |
| `GET /buildings?lga_id=...` | Individual buildings in one LGA (`limit` up to 1000, `offset`) |

- **IDs or names:** `{state}` and `{lga}` accept either, e.g. `/states/Lagos/lgas/Ikeja`.
- **`/buildings` by name:** `?lga=Ikeja` works. Some LGA names exist in more than one state (e.g. Surulere in Lagos and Oyo); for those, add `&state=Lagos` or use `lga_id`. Otherwise the API returns 409 with the options.
- **Count fields:** `total_buildings`, `storey_1`, `storey_2`, `storey_3_plus`, and `height_unknown` (detected, but no height reading). The four categories add up to the total.

## Per-building data (optional)

Use this when you need one row per building (coordinates, area, height), not just totals.

```
python 01_extract.py --lga Ikeja --buildings            # Drive export, one task per LGA
python 02_classify.py buildings_Ikeja_<ID>.csv          # adds storey_class -> *_classified.csv
python import_buildings.py buildings_Ikeja_<ID>_classified.csv
```

- **Re-importing:** safe; a building already stored for that LGA is updated, not duplicated.
- **LGA IDs:** exports now include `lga_id`. For older CSVs without it, the ID is looked up from the LGA name, so run `import_summaries.py` first. If the name exists in more than one state, pass `--lga-id <shapeID>`.

## Fallback: LGAs too big for a direct request

Very large LGAs can exceed Earth Engine's limit for direct requests. Failures are listed in `results/failed_lgas.txt`. Export them to Drive instead:

```
python 01_extract.py --lga NAME --export      # or --all --export for everything in one task
```

Download the CSV, then merge it together with the direct results:

```
python 03_merge_summaries.py results/lga_summary.csv path/to/downloaded.csv
```

## Known limitations

- **Rough heights:** they're estimated from 10 m Sentinel-2 imagery. Check the storey cut-offs against labelled local buildings before relying on the class splits. Rural LGAs with many small buildings can have a high share of `height_unknown`.
- **Boundary double counting:** a building that crosses an LGA boundary is counted in both LGAs.
