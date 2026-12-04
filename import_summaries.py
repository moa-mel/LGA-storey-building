import csv
import json
import os

from database import (
    SessionLocal,
    State,
    LGASummary,
    initialize_database,
)

INDEX_FILE = "results/lga_index.json"
SUMMARY_FILE = "results/nigeria_lga_summary.csv"

COUNT_COLUMNS = [
    "total_buildings",
    "height_unknown",
    "storey_1",
    "storey_2",
    "storey_3_plus",
]


def load_summaries():
    summaries = {}

    with open(SUMMARY_FILE, "r", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)

        for row in reader:
            lga_id = row.get("shapeID")

            if not lga_id:
                continue

            summaries[lga_id.strip()] = row

    return summaries


def import_data():
    if not os.path.exists(INDEX_FILE):
        raise SystemExit(
            f"Missing file: {INDEX_FILE}. Create it with: python 01_extract.py --index"
        )

    if not os.path.exists(SUMMARY_FILE):
        raise SystemExit(
            f"Missing file: {SUMMARY_FILE}. Create it with: python 03_merge_summaries.py"
        )

    with open(INDEX_FILE, "r", encoding="utf-8") as file:
        lga_index = json.load(file)

    summaries = load_summaries()

    initialize_database()
    session = SessionLocal()

    imported = 0
    missing = 0

    try:
        # PASS 1: Insert all parent states first.
        states = {}

        for entry in lga_index:
            state_id = str(entry["state_id"]).strip()
            state_name = entry["state"].strip()

            if not state_id or not state_name:
                raise ValueError(f"Missing state ID or name in entry: {entry}")

            # Keep one record per state ID.
            states[state_id] = state_name

        for state_id, state_name in states.items():
            state = session.get(State, state_id)

            if state is None:
                session.add(State(
                    state_id=state_id,
                    name=state_name,
                ))
            else:
                state.name = state_name

        # Make sure states are inserted before any LGA summary rows.
        session.flush()

        # PASS 2: Insert or update LGA summaries.
        for entry in lga_index:
            lga_id = str(entry["shapeID"]).strip()
            lga_name = entry["lga"].strip()
            state_id = str(entry["state_id"]).strip()
            state_name = entry["state"].strip()

            summary = summaries.get(lga_id)

            lga_record = session.get(LGASummary, lga_id)

            if lga_record is None:
                lga_record = LGASummary(lga_id=lga_id)
                session.add(lga_record)

            lga_record.lga = lga_name
            lga_record.state_id = state_id
            lga_record.state = state_name

            if summary:
                lga_record.image_year = summary.get("image_year") or None

                for column in COUNT_COLUMNS:
                    value = summary.get(column)
                    setattr(
                        lga_record,
                        column,
                        int(float(value)) if value not in (None, "") else None,
                    )

                imported += 1
            else:
                lga_record.image_year = None

                for column in COUNT_COLUMNS:
                    setattr(lga_record, column, None)

                missing += 1

        session.commit()

        print("Import completed successfully!")
        print(f"States: {len(states)}")
        print(f"Total LGAs: {len(lga_index)}")
        print(f"LGAs with summaries: {imported}")
        print(f"LGAs without summaries: {missing}")

    except Exception:
        session.rollback()
        raise

    finally:
        session.close()


if __name__ == "__main__":
    import_data()