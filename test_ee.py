import ee
import os
from dotenv import load_dotenv

load_dotenv()

CLOUD_PROJECT = os.getenv("CLOUD_PROJECT")

try:
    ee.Initialize(project=CLOUD_PROJECT)

    print("Earth Engine connected successfully!")

    dataset = ee.ImageCollection(
        "GOOGLE/Research/open-buildings-temporal/v1"
    )

    print("Temporal dataset image count:", dataset.size().getInfo())

except Exception as error:
    print("Error:", error)