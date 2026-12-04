"""Earth Engine logic shared by 01_extract.py and api.py."""
import csv
import json
import os
import threading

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
INDEX_JSON = os.path.join(RESULTS_DIR, "lga_index.json")

LGA_ASSET = "WM/geoLab/geoBoundaries/600/ADM2"
STATE_ASSET = "WM/geoLab/geoBoundaries/600/ADM1"
BUILDINGS_ASSET = "GOOGLE/Research/open-buildings/v3/polygons"
HEIGHT_ASSET = "GOOGLE/Research/open-buildings-temporal/v1"

_results_lock = threading.Lock()


def initialize():
    load_dotenv()
    project = os.getenv("CLOUD_PROJECT")
    if not project:
        raise SystemExit("CLOUD_PROJECT is missing. Add CLOUD_PROJECT=your-project-id to .env.")
    ee.Initialize(project=project)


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


def buildings_in(geometry):
    return (
        ee.FeatureCollection(BUILDINGS_ASSET)
        .filterBounds(geometry)
        .filter(ee.Filter.gte("confidence", MIN_CONFIDENCE))
    )


def lga_summary(lga):
    """Building counts by storey class for one LGA, as an ee.Feature."""
    lga = ee.Feature(lga)
    geometry = lga.geometry()

    height, latest = latest_height_image(geometry)
    buildings = buildings_in(geometry)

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
        "height_unknown": total.subtract(classified).toInt(),
        "storey_1": histogram.get("storey_1", 0),
        "storey_2": histogram.get("storey_2", 0),
        "storey_3_plus": histogram.get("storey_3_plus", 0),
    })


def fetch_summary(shape_id):
    """Compute one LGA's summary directly (no Drive export). Returns a dict."""
    lga = lgas().filter(ee.Filter.eq("shapeID", shape_id)).first()
    return lga_summary(lga).toDictionary().getInfo()


# ---------------------------------------------------------------------------
# LGA list and LGA -> state index
# ---------------------------------------------------------------------------

def list_lgas():
    """[(name, shapeID), ...] without downloading any geometry."""
    pairs = (
        lgas()
        .reduceColumns(ee.Reducer.toList(2), ["shapeName", "shapeID"])
        .get("list")
        .getInfo()
    )
    return [(name, shape_id) for name, shape_id in pairs]


def lga_index(refresh=False):
    """Every LGA with its state: [{lga, shapeID, state, state_id}, ...].

    Built once in Earth Engine (state = the state containing the LGA centroid)
    and cached in results/lga_index.json.
    """
    if not refresh and os.path.exists(INDEX_JSON):
        with open(INDEX_JSON, encoding="utf-8") as f:
            return json.load(f)

    state_fc = states()

    def attach_state(feature):
        matches = state_fc.filterBounds(feature.geometry().centroid(100))
        found = matches.size().gt(0)
        return ee.Feature(None, {
            "lga": feature.get("shapeName"),
            "shapeID": feature.get("shapeID"),
            "state": ee.Algorithms.If(found, matches.first().get("shapeName"), "Unknown"),
            "state_id": ee.Algorithms.If(found, matches.first().get("shapeID"), "Unknown"),
        })

    columns = ["lga", "shapeID", "state", "state_id"]
    rows = (
        lgas().map(attach_state)
        .reduceColumns(ee.Reducer.toList(len(columns)), columns)
        .get("list")
        .getInfo()
    )
    index = [dict(zip(columns, row)) for row in rows]

    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(INDEX_JSON, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=1)
    return index


# ---------------------------------------------------------------------------
# Saved results (results/lga_summary.csv), shared by the script and the API
# ---------------------------------------------------------------------------

def load_results():
    if not os.path.exists(SUMMARY_CSV):
        return {}
    with open(SUMMARY_CSV, newline="", encoding="utf-8") as f:
        return {row["shapeID"]: row for row in csv.DictReader(f)}


def save_result(row):
    """Insert or replace one LGA row. Safe to call from several threads."""
    with _results_lock:
        rows = load_results()
        rows[row["shapeID"]] = row
        os.makedirs(RESULTS_DIR, exist_ok=True)
        ordered = sorted(rows.values(), key=lambda r: (r["state"], r["lga"]))
        tmp = SUMMARY_CSV + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(ordered)
        os.replace(tmp, SUMMARY_CSV)
