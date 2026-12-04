"""Import classified per-building CSVs (from 02_classify.py) into the buildings table.

    python import_buildings.py buildings_Ikeja_XXXX_classified.csv [more.csv ...]
    python import_buildings.py old_export_classified.csv --lga-id <shapeID>

Safe to re-run: a building already stored for the same LGA is updated, not duplicated.

Each row needs an LGA ID. New exports from `01_extract.py --buildings` include an
`lga_id` column. For older CSVs without it, the ID is looked up from the LGA name in
lga_summaries (run import_summaries.py first). If the name exists in more than one
state, pass --lga-id.
"""
import argparse
import csv

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from database import Building, LGASummary, SessionLocal, initialize_database

BATCH_SIZE = 5000
UPDATE_COLUMNS = ["lga", "latitude", "longitude", "area_in_meters",
                  "confidence", "median", "storey_class"]


def to_float(value):
    return float(value) if value not in (None, "") else None


def lga_ids_by_name(session):
    """{lowercase LGA name: [shapeID, ...]} from lga_summaries."""
    lookup = {}
    for lga_id, name in session.query(LGASummary.lga_id, LGASummary.lga):
        lookup.setdefault(name.lower(), []).append(lga_id)
    return lookup


def resolve_lga_id(row, override, lookup, path):
    if override:
        return override
    if row.get("lga_id"):
        return row["lga_id"].strip()

    name = (row.get("lga") or "").strip()
    matches = lookup.get(name.lower(), [])
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SystemExit(
            f"{path}: LGA '{name}' is not in lga_summaries. "
            "Run import_summaries.py first, or pass --lga-id."
        )
    raise SystemExit(
        f"{path}: LGA name '{name}' exists in more than one state ({', '.join(matches)}). "
        "Pass --lga-id with the right one."
    )


def flush(session, batch):
    if not batch:
        return
    statement = insert(Building).values(batch)
    statement = statement.on_conflict_do_update(
        index_elements=["building_id", "lga_id"],
        set_={column: statement.excluded[column] for column in UPDATE_COLUMNS},
    )
    session.execute(statement)
    batch.clear()


def import_csv(session, path, override, lookup):
    count = 0
    batch = []

    with open(path, newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            if "storey_class" not in row:
                raise SystemExit(f"{path}: no storey_class column. Run 02_classify.py on it first.")

            batch.append({
                "building_id": row["building_id"],
                "lga_id": resolve_lga_id(row, override, lookup, path),
                "lga": (row.get("lga") or "").strip(),
                "latitude": to_float(row.get("latitude")),
                "longitude": to_float(row.get("longitude")),
                "area_in_meters": to_float(row.get("area_in_meters")),
                "confidence": to_float(row.get("confidence")),
                "median": to_float(row.get("median")),
                "storey_class": row["storey_class"],
            })
            count += 1

            if len(batch) >= BATCH_SIZE:
                flush(session, batch)

    flush(session, batch)
    return count


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="Classified CSV files from 02_classify.py")
    ap.add_argument("--lga-id", help="LGA shapeID for every row (for old CSVs without lga_id)")
    args = ap.parse_args()

    initialize_database()
    session = SessionLocal()

    try:
        lookup = lga_ids_by_name(session)
        if args.lga_id and not session.query(
            func.count(LGASummary.lga_id)
        ).filter(LGASummary.lga_id == args.lga_id).scalar():
            raise SystemExit(f"--lga-id {args.lga_id} is not in lga_summaries.")

        for path in args.paths:
            count = import_csv(session, path, args.lga_id, lookup)
            session.commit()  # one transaction per file: a bad file doesn't undo earlier ones
            print(f"Imported {count} buildings from {path}")

    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
