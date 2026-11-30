"""Step 1: building counts and estimated heights for any Nigerian LGA, or all of them.

Setup (once):
    pip install earthengine-api
    earthengine authenticate

Examples:
    python 01_extract.py --list                       # print all LGA names
    python 01_extract.py --lga Agege Ikeja            # building-level CSV per LGA (pilot / labeling)
    python 01_extract.py --all                        # one-row count summary per LGA, all of Nigeria

Output goes to your Google Drive as CSV files (Earth Engine exports).
"""
import argparse
import time
import ee
import os

CLOUD_PROJECT = os.getenv("CLOUD_PROJECT")

if not CLOUD_PROJECT:
    raise RuntimeError(
        "CLOUD_PROJECT is missing. Add it to your environment variables."
    )
MIN_CONFIDENCE = 0.75                       # footprint confidence cutoff
YEAR_START = 1767225600                     # 1 Jan 2026 00:00:00 UTC (epoch seconds)
YEAR_END = 1798761600                       # 1 Jan 2027 00:00:00 UTC (epoch seconds)
CUT_1_TO_2 = 4.5                            # metres, provisional
CUT_2_TO_3 = 7.5
MAX_ACTIVE_TASKS = 20                       # how many exports to keep running at once

ap = argparse.ArgumentParser()
ap.add_argument("--list", action="store_true", help="print all Nigerian LGA names and exit")
ap.add_argument("--lga", nargs="+", help="one or more LGA names")
ap.add_argument("--all", action="store_true", help="summary counts for every LGA")
args = ap.parse_args()

ee.Initialize(project=CLOUD_PROJECT)

all_lgas = (ee.FeatureCollection("WM/geoLab/geoBoundaries/600/ADM2")
            .filter(ee.Filter.eq("shapeGroup", "NGA")))

if args.list:
    for n in sorted(all_lgas.aggregate_array("shapeName").getInfo()):
        print(n)
    raise SystemExit

if args.all:
    lga_list = all_lgas.toList(all_lgas.size()).getInfo()
elif args.lga:
    lga_list = []
    for name in args.lga:
        found = all_lgas.filter(ee.Filter.stringContains("shapeName", name)).toList(50).getInfo()
        print("%s -> %s" % (name, [f["properties"]["shapeName"] for f in found]))
        lga_list += found
    if not lga_list:
        raise SystemExit("No LGA matched. Use --list to see the names.")
else:
    raise SystemExit("Give --lga NAME [NAME ...] or --all (or --list).")

print("LGAs to process:", len(lga_list))

# Height image (2023), built once and reused for every LGA
heights_all = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1")
               .filter(ee.Filter.And(
                   ee.Filter.gte("inference_time_epoch_s", YEAR_START),
                   ee.Filter.lt("inference_time_epoch_s", YEAR_END)))
               .select("building_height"))

states = ee.FeatureCollection("WM/geoLab/geoBoundaries/600/ADM1")   # assumed same naming pattern; check on first run


def state_of(geom):
    try:
        s = states.filter(ee.Filter.eq("shapeGroup", "NGA")).filterBounds(geom.centroid(100)).first()
        return s.get("shapeName").getInfo()
    except Exception:
        return ""


def wait_for_slot():
    while True:
        active = [t for t in ee.batch.Task.list() if t.state in ("READY", "RUNNING")]
        if len(active) < MAX_ACTIVE_TASKS:
            return
        time.sleep(30)


for feat in lga_list:
    props = feat["properties"]
    name, sid = props["shapeName"], props["shapeID"]
    geom = ee.Feature(feat).geometry()
    heights = heights_all.filterBounds(geom).mosaic()
    buildings = (ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons")
                 .filterBounds(geom)
                 .filter(ee.Filter.gte("confidence", MIN_CONFIDENCE)))
    result = heights.reduceRegions(collection=buildings, reducer=ee.Reducer.median(),
                                   scale=4, tileScale=4)
    safe = "".join(c if c.isalnum() else "_" for c in name) + "_" + str(sid)[-6:]

    if args.all:
        valid = result.filter(ee.Filter.notNull(["median"]))
        row = ee.Feature(None, {
            "lga": name, "shapeID": sid, "state": state_of(geom),
            "total_buildings": result.size(),
            "no_height_value": result.size().subtract(valid.size()),
            "storey_1": valid.filter(ee.Filter.lt("median", CUT_1_TO_2)).size(),
            "storey_2": valid.filter(ee.Filter.And(ee.Filter.gte("median", CUT_1_TO_2),
                                                    ee.Filter.lt("median", CUT_2_TO_3))).size(),
            "storey_3_plus": valid.filter(ee.Filter.gte("median", CUT_2_TO_3)).size()})
        out, desc = ee.FeatureCollection([row]), "summary_" + safe
        selectors = ["lga", "state", "shapeID", "total_buildings", "no_height_value",
                     "storey_1", "storey_2", "storey_3_plus"]
    else:
        out, desc = result, "buildings_" + safe
        selectors = ["latitude", "longitude", "area_in_meters", "confidence", "median"]

    wait_for_slot()
    ee.batch.Export.table.toDrive(collection=out, description=desc, fileFormat="CSV",
                                  selectors=selectors).start()
    print("started:", desc)

print("All exports submitted. Watch them in the Earth Engine Tasks tab; files land in Google Drive.")
if args.all:
    print("When done, put the summary_*.csv files in one folder and run 03_merge_summaries.py FOLDER")
else:
    print("When done, run: python 02_classify.py buildings_<name>_<id>.csv")
