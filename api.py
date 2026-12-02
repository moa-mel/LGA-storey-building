"""HTTP API: building counts by storey class for one state or LGA, on demand.

Answers from results/lga_summary.csv when an LGA is already counted (instant),
otherwise computes it in Earth Engine, saves it, and returns it. The same file
is filled by `01_extract.py --all`, so the two share one cache.

    pip install -r requirements.txt
    uvicorn api:app --port 8000
    # interactive docs: http://localhost:8000/docs

Endpoints (state and LGA can be given by geoBoundaries ID or by name):
    GET /states
    GET /states/{state}/lgas                  LGAs in a state, with counts already saved
    GET /states/{state}/summary               totals for a state (computes missing LGAs)
    GET /states/{state}/lgas/{lga}            one LGA
    GET /lgas/{lga_id}                        one LGA by its shapeID
Add ?refresh=true to recompute instead of using saved results.
"""
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from buildings import fetch_summary, initialize, lga_index, load_results, save_result

COUNT_FIELDS = ["total_buildings", "height_unknown", "storey_1", "storey_2", "storey_3_plus"]
STATE_WORKERS = 4

INDEX = []          # [{lga, shapeID, state, state_id}, ...]
BY_LGA_ID = {}
_lga_locks = defaultdict(threading.Lock)


@asynccontextmanager
async def lifespan(_app):
    initialize()
    INDEX.extend(lga_index())  # first start builds results/lga_index.json; later starts read it
    BY_LGA_ID.update({entry["shapeID"]: entry for entry in INDEX})
    yield


app = FastAPI(title="LGA storey building counts", lifespan=lifespan)


# ---------------------------------------------------------------------------

def find_state(state_ref):
    ref = state_ref.casefold()
    matches = [e for e in INDEX if e["state_id"].casefold() == ref or e["state"].casefold() == ref]
    if not matches:
        raise HTTPException(404, f"State not found: {state_ref}. See GET /states.")
    return matches[0]["state_id"], matches[0]["state"]


def lgas_in_state(state_id):
    return sorted((e for e in INDEX if e["state_id"] == state_id), key=lambda e: e["lga"])


def to_numbers(row):
    out = dict(row)
    for field in COUNT_FIELDS:
        out[field] = int(float(out[field]))
    return out


def get_counts(lga_id, refresh=False):
    """Saved counts for an LGA, computing and saving them if missing."""
    if not refresh:
        saved = load_results().get(lga_id)
        if saved:
            return to_numbers(saved)

    # One computation per LGA at a time; a second request waits and reuses the result.
    with _lga_locks[lga_id]:
        if not refresh:
            saved = load_results().get(lga_id)
            if saved:
                return to_numbers(saved)
        try:
            row = fetch_summary(lga_id)
        except Exception as exc:
            raise HTTPException(
                502,
                f"Earth Engine could not compute this LGA directly: {exc}. "
                "Large LGAs may need: python 01_extract.py --lga NAME --export",
            )
        save_result(row)
        return to_numbers(row)


def with_ids(row, entry):
    return {"state_id": entry["state_id"], "lga_id": entry["shapeID"], **row}


# ---------------------------------------------------------------------------

@app.get("/states")
def list_states():
    counts = defaultdict(int)
    names = {}
    for e in INDEX:
        counts[e["state_id"]] += 1
        names[e["state_id"]] = e["state"]
    return sorted(
        ({"state_id": sid, "state": names[sid], "lga_count": n} for sid, n in counts.items()),
        key=lambda s: s["state"],
    )


@app.get("/states/{state}/lgas")
def list_state_lgas(state: str):
    """LGAs in a state. Counts are included where already saved, otherwise null."""
    state_id, state_name = find_state(state)
    saved = load_results()
    return {
        "state_id": state_id,
        "state": state_name,
        "lgas": [
            {
                "lga_id": e["shapeID"],
                "lga": e["lga"],
                "counts": to_numbers(saved[e["shapeID"]]) if e["shapeID"] in saved else None,
            }
            for e in lgas_in_state(state_id)
        ],
    }


@app.get("/states/{state}/summary")
def state_summary(state: str, refresh: bool = False):
    """Totals for a state. Missing LGAs are computed now, which can take minutes."""
    state_id, state_name = find_state(state)
    entries = lgas_in_state(state_id)

    def safe_counts(entry):
        try:
            return with_ids(get_counts(entry["shapeID"], refresh), entry), None
        except HTTPException as exc:
            return None, {"lga_id": entry["shapeID"], "lga": entry["lga"], "error": exc.detail}

    with ThreadPoolExecutor(max_workers=STATE_WORKERS) as pool:
        results = list(pool.map(safe_counts, entries))

    rows = [r for r, _ in results if r]
    failed = [f for _, f in results if f]
    totals = {field: sum(r[field] for r in rows) for field in COUNT_FIELDS}

    return {
        "state_id": state_id,
        "state": state_name,
        "lga_count": len(entries),
        "lgas_counted": len(rows),
        "totals": totals,
        "lgas": rows,
        "failed": failed,
    }


@app.get("/states/{state}/lgas/{lga}")
def state_lga(state: str, lga: str, refresh: bool = False):
    state_id, _ = find_state(state)
    ref = lga.casefold()
    for entry in lgas_in_state(state_id):
        if entry["shapeID"].casefold() == ref or entry["lga"].casefold() == ref:
            return with_ids(get_counts(entry["shapeID"], refresh), entry)
    raise HTTPException(404, f"LGA not found in this state: {lga}. See GET /states/{state}/lgas.")


@app.get("/lgas/{lga_id}")
def lga_by_id(lga_id: str, refresh: bool = False):
    entry = BY_LGA_ID.get(lga_id)
    if not entry:
        raise HTTPException(404, f"LGA ID not found: {lga_id}")
    return with_ids(get_counts(lga_id, refresh), entry)
