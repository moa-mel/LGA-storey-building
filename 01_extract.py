import argparse
import os
import re
import time

import ee
from dotenv import load_dotenv

load_dotenv()

CLOUD_PROJECT = os.getenv("CLOUD_PROJECT")

if not CLOUD_PROJECT:
    raise RuntimeError(
        "CLOUD_PROJECT is missing. Add CLOUD_PROJECT=your-project-id "
        "to your .env file."
    )

# Configuration
MIN_CONFIDENCE = 0.75

# Open Buildings Temporal V1 coverage ends in 2023.
TEMPORAL_START = "2016-06-30"
TEMPORAL_END = "2023-07-01"

# Provisional height thresholds. Validate with labelled Nigerian buildings.
CUT_1_TO_2 = 4.5
CUT_2_TO_3 = 7.5

# Keep this conservative. Increase only if your EE quota permits it.
MAX_ACTIVE_TASKS = 5
TASK_POLL_SECONDS = 30

ap = argparse.ArgumentParser()
ap.add_argument(
    "--list",
    action="store_true",
    help="Print all Nigerian LGA names."
)
ap.add_argument(
    "--lga",
    nargs="+",
    help="Extract building-level data for one or more exact LGA names."
)
ap.add_argument(
    "--all",
    action="store_true",
    help="Generate building count summaries for all Nigerian LGAs."
)
args = ap.parse_args()

if sum([args.list, bool(args.lga), args.all]) != 1:
    raise SystemExit("Choose exactly one mode: --list, --lga, or --all.")

ee.Initialize(project=CLOUD_PROJECT)

all_lgas = (
    ee.FeatureCollection("WM/geoLab/geoBoundaries/600/ADM2")
    .filter(ee.Filter.eq("shapeGroup", "NGA"))
)

states = (
    ee.FeatureCollection("WM/geoLab/geoBoundaries/600/ADM1")
    .filter(ee.Filter.eq("shapeGroup", "NGA"))
)

if args.list:
    names = all_lgas.aggregate_array("shapeName").getInfo()
    for name in sorted(names):
        print(name)
    raise SystemExit(0)


def safe_name(value):
    """Create a safe filename component."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_")


def resolve_lga_names(requested_names):
    """
    Resolve names using case-insensitive exact matching.
    Avoids accidental partial matches such as similar LGA names.
    """
    available = all_lgas.aggregate_array("shapeName").getInfo()
    lookup = {str(name).casefold(): name for name in available}

    resolved = []
    missing = []

    for requested in requested_names:
        match = lookup.get(requested.casefold())
        if match:
            resolved.append(match)
        else:
            missing.append(requested)

    if missing:
        raise SystemExit(
            "These LGA names were not found: "
            + ", ".join(missing)
            + ". Run --list to see valid names."
        )

    # Remove duplicate names while preserving order.
    return list(dict.fromkeys(resolved))


def get_state_name(geometry):
    """Find the state containing the LGA centroid."""
    matches = states.filterBounds(geometry.centroid(100))

    if matches.size().getInfo() == 0:
        return "Unknown"

    return matches.first().get("shapeName").getInfo() or "Unknown"


def get_latest_height_image(geometry):
    """
    Select the latest available temporal image timestamp intersecting
    this LGA. Mosaic only tiles from that timestamp, not multiple years.
    """
    collection = (
        ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1")
        .filterDate(TEMPORAL_START, TEMPORAL_END)
        .filterBounds(geometry)
    )

    timestamps = (
        ee.List(collection.aggregate_array("system:time_start"))
        .distinct()
        .sort()
    )

    timestamp_count = timestamps.size().getInfo()

    if not timestamp_count:
        raise RuntimeError(
            "No Open Buildings Temporal imagery found for this LGA."
        )

    latest_timestamp = ee.Number(timestamps.get(-1))

    latest_collection = collection.filter(
        ee.Filter.eq("system:time_start", latest_timestamp)
    )

    image = latest_collection.mosaic()

    # Exclude pixels where no building is detected and zero-height pixels.
    presence = image.select("building_presence")
    height = image.select("building_height")

    height = (
        height
        .updateMask(presence.gt(0))
        .updateMask(height.gt(0))
    )

    return height, latest_timestamp.getInfo()


def add_building_metadata(feature, lga_name, state_name):
    """Attach stable source ID, centroid coordinates and LGA metadata."""
    feature = ee.Feature(feature)
    centroid = feature.geometry().centroid(1).coordinates()

    return feature.set({
        "building_id": feature.id(),
        "latitude": centroid.get(1),
        "longitude": centroid.get(0),
        "lga": lga_name,
        "state": state_name,
    })


def wait_for_slot():
    """Wait until the number of active Earth Engine tasks is below limit."""
    while True:
        active = [
            task for task in ee.batch.Task.list()
            if task.state in ("READY", "RUNNING")
        ]

        if len(active) < MAX_ACTIVE_TASKS:
            return

        print(
            f"{len(active)} Earth Engine tasks are active. "
            f"Waiting {TASK_POLL_SECONDS} seconds..."
        )
        time.sleep(TASK_POLL_SECONDS)


if args.all:
    # This retrieves the LGA features and geometries in one request.
    # For a national run, allow time for this request to complete.
    lga_list = all_lgas.toList(all_lgas.size()).getInfo()

elif args.lga:
    exact_names = resolve_lga_names(args.lga)
    lga_list = []

    for name in exact_names:
        feature = (
            all_lgas
            .filter(ee.Filter.eq("shapeName", name))
            .first()
            .getInfo()
        )
        lga_list.append(feature)

print("LGAs to process:", len(lga_list))

for index, feature_data in enumerate(lga_list, start=1):
    props = feature_data["properties"]

    lga_name = props["shapeName"]
    shape_id = props["shapeID"]

    print(f"\n[{index}/{len(lga_list)}] Processing {lga_name}")

    geometry = ee.Feature(feature_data).geometry()
    state_name = get_state_name(geometry)

    try:
        height_image, image_timestamp = get_latest_height_image(geometry)
    except Exception as exc:
        print(f"Skipping {lga_name}: could not obtain height imagery: {exc}")
        continue

    buildings = (
        ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons")
        .filterBounds(geometry)
        .filter(ee.Filter.gte("confidence", MIN_CONFIDENCE))
        .map(
            lambda feature: add_building_metadata(
                feature, lga_name, state_name
            )
        )
    )

    # Attach the median temporal height value to each building footprint.
    result = height_image.reduceRegions(
        collection=buildings,
        reducer=ee.Reducer.median(),
        scale=4,
        tileScale=4
    )

    filename = f"{safe_name(lga_name)}_{safe_name(shape_id)}"
    image_year = time.strftime(
        "%Y",
        time.gmtime(image_timestamp / 1000)
    )

    if args.all:
        # Only positive, non-null heights are considered classifiable.
        valid = result.filter(ee.Filter.notNull(["median"]))

        summary = ee.Feature(None, {
            "lga": lga_name,
            "state": state_name,
            "shapeID": shape_id,
            "image_year": image_year,
            "total_buildings": result.size(),
            "height_unknown": result.size().subtract(valid.size()),

            "storey_1": valid.filter(
                ee.Filter.lt("median", CUT_1_TO_2)
            ).size(),

            "storey_2": valid.filter(
                ee.Filter.And(
                    ee.Filter.gte("median", CUT_1_TO_2),
                    ee.Filter.lt("median", CUT_2_TO_3)
                )
            ).size(),

            "storey_3_plus": valid.filter(
                ee.Filter.gte("median", CUT_2_TO_3)
            ).size()
        })

        output = ee.FeatureCollection([summary])
        description = f"summary_{filename}"

        selectors = [
            "lga",
            "state",
            "shapeID",
            "image_year",
            "total_buildings",
            "height_unknown",
            "storey_1",
            "storey_2",
            "storey_3_plus"
        ]

    else:
        output = result
        description = f"buildings_{filename}"

        selectors = [
            "building_id",
            "lga",
            "state",
            "latitude",
            "longitude",
            "area_in_meters",
            "confidence",
            "median"
        ]

    wait_for_slot()

    task = ee.batch.Export.table.toDrive(
        collection=output,
        description=description,
        fileFormat="CSV",
        selectors=selectors
    )

    task.start()

    print(
        f"Export started: {description} "
        f"(imagery year: {image_year}, state: {state_name})"
    )

print("\nAll export tasks have been submitted.")
print("Check the Earth Engine Tasks tab for their status.")
print("Completed CSV files will appear in your Google Drive.")

if args.all:
    print(
        "\nAfter all summary exports finish, download the summary CSV files "
        "into one folder and run:\n"
        "python 03_merge_summaries.py FOLDER_NAME"
    )
else:
    print(
        "\nAfter the building export finishes, run:\n"
        "python 02_classify.py buildings_<LGA>_<ID>.csv"
    )