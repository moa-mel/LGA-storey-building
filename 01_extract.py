"""Count buildings per Nigerian LGA by storey class (1, 2, 3+).

Earth Engine does the counting on its side and returns only the numbers,
so there is no Drive export or CSV download in the default mode.

    python 01_extract.py --list
    python 01_extract.py --lga "Lagos Island" Ikeja
    python 01_extract.py --state Lagos Ogun       # every LGA in these states, plus state totals
    python 01_extract.py --all                    # resumable; skips LGAs already done
    python 01_extract.py --all --workers 8        # more LGAs in parallel

Fallbacks (use Drive export tasks):
    python 01_extract.py --lga Alimosho --export  # summary for LGAs too big for direct mode
    python 01_extract.py --all --export           # one export containing all LGA summaries
    python 01_extract.py --lga Ikeja --buildings  # one row per building, then run 02_classify.py

Other:
    python 01_extract.py --index                  # rebuild results/lga_index.json (LGA -> state)

Results of direct mode go to results/lga_summary.csv. To serve them through the API:
    python 03_merge_summaries.py && python import_summaries.py
"""
import argparse
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import ee

from buildings import (
    INDEX_JSON,
    RESULTS_DIR,
    SUMMARY_CSV,
    buildings_in,
    fetch_summary,
    initialize,
    latest_height_image,
    lga_index,
    lga_summary,
    lgas,
    list_lgas,
    load_results,
    save_result,
)
from config import SUMMARY_FIELDS

FAILED_TXT = os.path.join(RESULTS_DIR, "failed_lgas.txt")
MAX_ACTIVE_TASKS = 5
TASK_POLL_SECONDS = 30


def safe_name(value):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_")


def resolve_lgas(requested, available):
    """Case-insensitive exact name match. Returns [(name, shapeID), ...]."""
    lookup = {}
    for name, shape_id in available:
        lookup.setdefault(name.casefold(), []).append((name, shape_id))

    resolved, missing = [], []
    for name in requested:
        matches = lookup.get(name.casefold())
        if matches:
            resolved.extend(matches)
        else:
            missing.append(name)

    if missing:
        raise SystemExit(
            "These LGA names were not found: " + ", ".join(missing)
            + ". Run --list to see valid names."
        )
    return list(dict.fromkeys(resolved))


def resolve_states(requested):
    """LGAs in the requested states (by name or state ID). Returns ([(name, shapeID)], {state: [shapeIDs]})."""
    index = lga_index()
    by_state = {}
    for entry in index:
        by_state.setdefault(entry["state"], []).append(entry)

    lookup = {}
    for state, entries in by_state.items():
        lookup[state.casefold()] = state
        lookup[entries[0]["state_id"].casefold()] = state

    targets, groups, missing = [], {}, []
    for ref in requested:
        state = lookup.get(ref.casefold())
        if not state:
            missing.append(ref)
            continue
        entries = sorted(by_state[state], key=lambda e: e["lga"])
        groups[state] = [e["shapeID"] for e in entries]
        targets.extend((e["lga"], e["shapeID"]) for e in entries)

    if missing:
        raise SystemExit(
            "These states were not found: " + ", ".join(missing)
            + ". Valid states: " + ", ".join(sorted(by_state))
        )
    return list(dict.fromkeys(targets)), groups


def print_state_totals(groups):
    rows = load_results()
    fields = ["total_buildings", "storey_1", "storey_2", "storey_3_plus", "height_unknown"]
    for state, shape_ids in groups.items():
        done = [rows[sid] for sid in shape_ids if sid in rows]
        totals = {f: sum(int(float(r[f])) for r in done) for f in fields}
        print(f"\n=== {state}: {len(done)}/{len(shape_ids)} LGAs counted ===")
        for r in sorted(done, key=lambda r: r["lga"]):
            print_row(r)
        print(
            f"  TOTAL: total={totals['total_buildings']}  1-storey={totals['storey_1']}  "
            f"2-storey={totals['storey_2']}  3+={totals['storey_3_plus']}  "
            f"unknown={totals['height_unknown']}"
        )


def print_row(row):
    print(
        f"  {row['lga']} ({row['state']}, imagery {row['image_year']}): "
        f"total={row['total_buildings']}  1-storey={row['storey_1']}  "
        f"2-storey={row['storey_2']}  3+={row['storey_3_plus']}  "
        f"unknown={row['height_unknown']}"
    )


def run_direct(targets, workers, skip_done):
    if skip_done:
        done_ids = load_results()
        before = len(targets)
        targets = [t for t in targets if t[1] not in done_ids]
        if before != len(targets):
            print(f"Skipping {before - len(targets)} LGAs already in {SUMMARY_CSV}.")

    print(f"LGAs to count: {len(targets)} (workers: {workers})")
    failed = []
    started = time.time()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_summary, sid): (name, sid) for name, sid in targets}
        for done, future in enumerate(as_completed(futures), start=1):
            name, sid = futures[future]
            try:
                row = future.result()
            except Exception as exc:
                failed.append((name, sid, str(exc)))
                print(f"[{done}/{len(targets)}] FAILED {name}: {exc}")
                continue
            save_result(row)  # save after each LGA so an interrupted run can resume
            print(f"[{done}/{len(targets)}] done")
            print_row(row)

    print(f"\nFinished in {time.time() - started:.0f}s. Results: {SUMMARY_CSV}")

    if failed:
        os.makedirs(RESULTS_DIR, exist_ok=True)
        with open(FAILED_TXT, "w", encoding="utf-8") as f:
            for name, sid, err in failed:
                f.write(f"{name}\t{sid}\t{err}\n")
        names = " ".join(f'"{name}"' for name, _, _ in failed)
        print(
            f"\n{len(failed)} LGAs failed (details in {FAILED_TXT}). Large LGAs can exceed "
            "Earth Engine's limit for direct requests. Retry with --all (it skips finished "
            f"LGAs), or export them instead:\n  python 01_extract.py --lga {names} --export"
        )


# ---------------------------------------------------------------------------
# Drive export fallbacks
# ---------------------------------------------------------------------------

def wait_for_slot():
    while True:
        active = [t for t in ee.batch.Task.list() if t.state in ("READY", "RUNNING")]
        if len(active) < MAX_ACTIVE_TASKS:
            return
        print(f"{len(active)} Earth Engine tasks active. Waiting {TASK_POLL_SECONDS}s...")
        time.sleep(TASK_POLL_SECONDS)


def start_export(collection, description, selectors):
    wait_for_slot()
    task = ee.batch.Export.table.toDrive(
        collection=collection,
        description=description,
        fileFormat="CSV",
        selectors=selectors,
    )
    task.start()
    print(f"Export started: {description}")


def export_summaries(shape_ids, description):
    collection = lgas().filter(ee.Filter.inList("shapeID", shape_ids)).map(lga_summary)
    start_export(collection, description, SUMMARY_FIELDS)
    print(
        "\nWhen the task finishes, download the CSV from Google Drive and run:\n"
        "  python 03_merge_summaries.py PATH_TO_CSV"
    )


def export_buildings(targets):
    for name, shape_id in targets:
        lga = lgas().filter(ee.Filter.eq("shapeID", shape_id)).first()
        geometry = lga.geometry()
        height, _ = latest_height_image(geometry)

        def add_metadata(feature, name=name, shape_id=shape_id):
            centroid = feature.geometry().centroid(1).coordinates()
            return feature.set({
                "building_id": feature.id(),
                "latitude": centroid.get(1),
                "longitude": centroid.get(0),
                "lga": name,
                "lga_id": shape_id,
            })

        measured = height.reduceRegions(
            collection=buildings_in(geometry).map(add_metadata),
            reducer=ee.Reducer.median(),
            scale=4,
            tileScale=4,
        )
        start_export(
            measured,
            f"buildings_{safe_name(name)}_{safe_name(shape_id)}",
            ["building_id", "lga", "lga_id", "latitude", "longitude",
             "area_in_meters", "confidence", "median"],
        )
    print(
        "\nWhen the exports finish, download them from Google Drive and run:\n"
        "  python 02_classify.py buildings_<LGA>_<ID>.csv"
    )


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="Print all Nigerian LGA names.")
    mode.add_argument("--lga", nargs="+", help="One or more exact LGA names.")
    mode.add_argument("--state", nargs="+",
                      help="One or more state names or IDs: every LGA in those states.")
    ap.add_argument("--refresh", action="store_true",
                    help="With --state: recompute LGAs that are already saved.")
    mode.add_argument("--all", action="store_true", help="All Nigerian LGAs.")
    mode.add_argument("--index", action="store_true",
                      help="Rebuild results/lga_index.json (LGA -> state) and exit.")
    ap.add_argument("--workers", type=int, default=4,
                    help="LGAs computed in parallel in direct mode (default 4).")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--export", action="store_true",
                     help="Export summaries to Google Drive instead of returning them directly.")
    out.add_argument("--buildings", action="store_true",
                     help="Export one row per building to Google Drive (with --lga or --state).")
    args = ap.parse_args()

    if args.buildings and not (args.lga or args.state):
        ap.error("--buildings works with --lga or --state only.")

    initialize()

    if args.index:
        index = lga_index(refresh=True)
        print(f"Wrote {INDEX_JSON}: {len(index)} LGAs in "
              f"{len({e['state_id'] for e in index})} states.")
        return

    if not args.list:
        # import_summaries.py needs this file. Built once in Earth Engine, then read from disk.
        lga_index()

    groups = None
    if args.state:
        targets, groups = resolve_states(args.state)
    else:
        available = list_lgas()
        if args.list:
            for name in sorted(name for name, _ in available):
                print(name)
            return
        targets = resolve_lgas(args.lga, available) if args.lga else available

    if args.buildings:
        export_buildings(targets)
    elif args.export:
        if args.all:
           description = "lga_summary_all"
        else:
           description = "lga_summary_selected"

        export_summaries([sid for _, sid in targets], description)
    # elif args.export:
    #     if args.all:
    #         description = "lga_summary_all"
    #     elif groups:
    #         description = "lga_summary_" + "_".join(safe_name(s) for s in groups)[:90]
    #     else:
    #         description = "lga_summary_" + "_".join(safe_name(sid) for _, sid in targets)[:90]
    #     export_summaries([sid for _, sid in targets], description)
    else:
        skip_done = args.all or (bool(args.state) and not args.refresh)
        run_direct(targets, args.workers, skip_done=skip_done)
        if groups:
            print_state_totals(groups)


if __name__ == "__main__":
    main()
