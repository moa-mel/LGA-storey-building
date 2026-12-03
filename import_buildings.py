import csv
import sys

from database import Building, SessionLocal, initialize_database


def import_csv(path):
    initialize_database()
    session = SessionLocal()

    try:
        with open(path, newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)

            for row in reader:
                building = Building(
                    building_id=row["building_id"],
                    lga=row["lga"],
                    latitude=float(row["latitude"]) if row.get("latitude") else None,
                    longitude=float(row["longitude"]) if row.get("longitude") else None,
                    area_in_meters=(
                        float(row["area_in_meters"])
                        if row.get("area_in_meters") else None
                    ),
                    confidence=float(row["confidence"]) if row.get("confidence") else None,
                    median=float(row["median"]) if row.get("median") else None,
                    storey_class=row["storey_class"],
                )

                session.merge(building)

        session.commit()
        print(f"Imported {path}")

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python import_buildings.py <classified.csv>")

    import_csv(sys.argv[1])