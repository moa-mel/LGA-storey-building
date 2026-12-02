"""Settings shared by all pipeline scripts. Change thresholds here only."""

# Minimum Open Buildings footprint confidence to count a building.
MIN_CONFIDENCE = 0.75

# Open Buildings Temporal V1 coverage ends in 2023.
TEMPORAL_START = "2016-06-30"
TEMPORAL_END = "2023-07-01"

# Provisional height thresholds in metres. Validate with labelled Nigerian buildings.
CUT_1_TO_2 = 4.5   # below this: 1 storey
CUT_2_TO_3 = 7.5   # at or above this: 3+ storeys (high rise)

# Class labels, in order of height.
CLASS_LABELS = ["storey_1", "storey_2", "storey_3_plus"]
UNKNOWN_LABEL = "height_unknown"

SUMMARY_FIELDS = [
    "lga",
    "state",
    "shapeID",
    "image_year",
    "total_buildings",
    "height_unknown",
    "storey_1",
    "storey_2",
    "storey_3_plus",
]
