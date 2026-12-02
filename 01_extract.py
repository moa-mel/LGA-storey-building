"""Count buildings per Nigerian LGA by storey class (1, 2, 3+).

Earth Engine does the counting on its side and returns only the numbers,
so there is no Drive export or CSV download in the default mode.

    python 01_extract.py --list
    python 01_extract.py --lga "Lagos Island" Ikeja
    python 01_extract.py --all                    # resumable; skips LGAs already done
    python 01_extract.py --all --workers 8        # more LGAs in parallel

Fallbacks (use Drive export tasks):
    python 01_extract.py --lga Alimosho --export  # summary for LGAs too big for direct mode
    python 01_extract.py --all --export           # one export containing all LGA summaries
    python 01_extract.py --lga Ikeja --buildings  # one row per building, then run 02_classify.py

Results of direct mode go to results/lga_summary.csv.
"""
import argparse
import csv
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import ee
from dotenv import load_dotenv

from config import (
    CLASS_LABELS,
    CUT_1_TO_2,
    CUT_2_TO_3,
    MIN_CONFIDENCE,
    SUMMARY_FIELDS,
    TEMPORAL_END,
    TEMPORAL_START,
)

RESULTS_DIR = "results"
SUMMARY_CSV = os.path.join(RESULTS_DIR, "lga_summary.csv")
FAILED_TXT = os.path.join(RESULTS_DIR, "failed_lgas.txt")

LGA_ASSET = "WM/geoLab/geoBoundaries/600/ADM2"
STATE_ASSET = "WM/geoLab/geoBoundaries/600/ADM1"
BUILDINGS_ASSET = "GOOGLE/Research/open-buildings/v3/polygons"
HEIGHT_ASSET = "GOOGLE/Research/open-buildings-temporal/v1"

MAX_ACTIVE_TASKS = 5
TASK_POLL_SECONDS = 30


# ---------------------------------------------------------------------------
# Earth Engine computation (runs on Google's servers)
# ---------------------------------------------------------------------------

def lgas():
    return ee.FeatureCollection(LGA_ASSET).filter(ee.Filter.eq("shapeGroup", "NGA"))


def states():
    return ee.FeatureCollection(STATE_ASSET).filter(ee.Filter.eq("shapeGroup", "NGA"))


def latest_height_image(geometry):
    """Height image from the latest timestamp covering this area, masked to buildings.

    Returns (image, latest_timestamp). If no imagery exists, the image is fully
    masked, so every building is counted as height_unknown instead of failing.
    """
    collection = (
        ee.ImageCollection(HEIGHT_ASSET)
        .filterDate(TEMPORAL_START, TEMPORAL_END)
        .filterBounds(geometry)
    )
    latest = collection.aggregate_max("system:time_start")
    mosaic = collection.filter(ee.Filter.eq("system:time_start", latest)).mosaic()

    empty = (
        ee.Image.constant([0, 0])
        .rename(["building_presence", "building_height"])
        .updateMask(0)
    )
    image = ee.Image(ee.Algorithms.If(collection.size().gt(0), mosaic, empty))

    presence = image.select("building_presence")
    height = image.select("building_height")
    height = height.updateMask(presence.gt(0)).updateMask(height.gt(0))
    return height, latest


def lga_summary(lga):
    """Building counts by storey class for one LGA, as an ee.Feature."""
    lga = ee.Feature(lga)
    geometry = lga.geometry()

    height, latest = latest_height_image(geometry)

    buildings = (
        ee.FeatureCollection(BUILDINGS_ASSET)
        .filterBounds(geometry)
        .filter(ee.Filter.gte("confidence", MIN_CONFIDENCE))
    )

    # Median height under each footprint, as property "median".
    measured = height.reduceRegions(
        collection=buildings,
        reducer=ee.Reducer.median(),
        scale=4,
        tileScale=4,
    )

    labels = ee.List(CLASS_LABELS)

    def classify(feature):
        median = ee.Number(feature.get("median"))
        index = median.gte(CUT_1_TO_2).add(median.gte(CUT_2_TO_3))
        return feature.set("cls", labels.get(index))

    # One pass over the buildings: histogram of class labels.
    histogram = ee.Dictionary(
        measured.filter(ee.Filter.notNull(["median"]))
        .map(classify)
        .aggregate_histogram("cls")
    )
    classified = ee.Number(ee.Algorithms.If(
        histogram.size().gt(0), histogram.values().reduce(ee.Reducer.sum()), 0
    ))
    total = buildings.size()

    state_matches = states().filterBounds(geometry.centroid(100))
    state = ee.Algorithms.If(
        state_matches.size().gt(0),
        state_matches.first().get("shapeName"),
        "Unknown",
    )
    image_year = ee.Algorithms.If(latest, ee.Date(latest).format("YYYY"), "none")

    return ee.Feature(None, {
        "lga": lga.get("shapeName"),
        "state": state,
        "shapeID": lga.get("shapeID"),
        "image_year": image_year,
        "total_buildings": total,
        "height_unknown": total.subtract(classified),
        "storey_1": histogram.get("storey_1", 0),
        "storey_2": histogram.get("storey_2", 0),
        "storey_3_plus": histogram.get("storey_3_plus", 0),
    })


# ---------------------------------------------------------------------------
# Local helpers
# ---------------------------------------------------------------------------

def safe_name(value):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_")


def list_lgas():
    """[(name, shapeID), ...] without downloading any geometry."""
    pairs = (
        lgas()
        .reduceColumns(ee.Reducer.toList(2), ["shapeName", "shapeID"])
        .get("list")
        .getInfo()
    )
    return [(name, shape_id) for name, shape_id in pairs]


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


def load_results():
    if not os.path.exists(SUMMARY_CSV):
        return {}
    with open(SUMMARY_CSV, newline="", encoding="utf-8") as f:
        return {row["shapeID"]: row for row in csv.DictReader(f)}


def save_results(rows):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    ordered = sorted(rows.values(), key=lambda r: (r["state"], r["lga"]))
    tmp = SUMMARY_CSV + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(ordered)
    os.replace(tmp, SUMMARY_CSV)


def fetch_summary(shape_id):
    lga = lgas().filter(ee.Filter.eq("shapeID", shape_id)).first()
    return lga_summary(lga).toDictionary().getInfo()


def print_row(row):
    print(
        f"  {row['lga']} ({row['state']}, imagery {row['image_year']}): "
        f"total={row['total_buildings']}  1-storey={row['storey_1']}  "
        f"2-storey={row['storey_2']}  3+={row['storey_3_plus']}  "
        f"unknown={row['height_unknown']}"
    )


def run_direct(targets, workers, skip_done):
    rows = load_results()
    if skip_done:
        before = len(targets)
        targets = [t for t in targets if t[1] not in rows]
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
            rows[sid] = row
            save_results(rows)  # save after each LGA so an interrupted run can resume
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

        def add_metadata(feature):
            centroid = feature.geometry().centroid(1).coordinates()
            return feature.set({
                "building_id": feature.id(),
                "latitude": centroid.get(1),
                "longitude": centroid.get(0),
                "lga": name,
            })

        buildings = (
            ee.FeatureCollection(BUILDINGS_ASSET)
            .filterBounds(geometry)
            .filter(ee.Filter.gte("confidence", MIN_CONFIDENCE))
            .map(add_metadata)
        )
        measured = height.reduceRegions(
            collection=buildings, reducer=ee.Reducer.median(), scale=4, tileScale=4
        )
        start_export(
            measured,
            f"buildings_{safe_name(name)}_{safe_name(shape_id)}",
            ["building_id", "lga", "latitude", "longitude",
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
    mode.add_argument("--all", action="store_true", help="All Nigerian LGAs.")
    ap.add_argument("--workers", type=int, default=4,
                    help="LGAs computed in parallel in direct mode (default 4).")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--export", action="store_true",
                     help="Export summaries to Google Drive instead of returning them directly.")
    out.add_argument("--buildings", action="store_true",
                     help="Export one row per building to Google Drive (with --lga only).")
    args = ap.parse_args()

    if args.buildings and not args.lga:
        ap.error("--buildings works with --lga only.")

    load_dotenv()
    project = os.getenv("CLOUD_PROJECT")
    if not project:
        raise SystemExit("CLOUD_PROJECT is missing. Add CLOUD_PROJECT=your-project-id to .env.")
    ee.Initialize(project=project)

    available = list_lgas()

    if args.list:
        for name in sorted(name for name, _ in available):
            print(name)
        return

    targets = resolve_lgas(args.lga, available) if args.lga else available

    if args.buildings:
        export_buildings(targets)
    elif args.export:
        description = "lga_summary_all" if args.all else "lga_summary_" + "_".join(
            safe_name(sid) for _, sid in targets)[:90]
        export_summaries([sid for _, sid in targets], description)
    else:
        run_direct(targets, args.workers, skip_done=args.all)


if __name__ == "__main__":
    main()
