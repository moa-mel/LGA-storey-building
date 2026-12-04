"""Read-only sanity checks on the PostgreSQL database. Changes nothing.

    python check_database.py

Uses DATABASE_URL from .env (same as the API). Prints PASS / WARN / FAIL per check.
"""
import csv
import os

from sqlalchemy import inspect, text

from config import CUT_1_TO_2, CUT_2_TO_3
from database import engine

SUMMARY_CSV = os.path.join("results", "nigeria_lga_summary.csv")
EXPECTED_STATES = 37      # 36 states + FCT
EXPECTED_LGAS = 772       # LGAs in geoBoundaries ADM2 (Nigeria officially has 774)

problems = {"FAIL": 0, "WARN": 0}


def report(level, message, rows=None, limit=10):
    if level in problems:
        problems[level] += 1
    print(f"[{level}] {message}")
    for row in (rows or [])[:limit]:
        print("        ", tuple(row))
    if rows and len(rows) > limit:
        print(f"         ... and {len(rows) - limit} more")


def scalar(conn, sql, **params):
    return conn.execute(text(sql), params).scalar()


def rows(conn, sql, **params):
    return conn.execute(text(sql), params).fetchall()


def main():
    host = engine.url.host or "local socket"
    print(f"Database: {engine.url.database} on {host}\n")

    tables = set(inspect(engine).get_table_names())
    for table in ("states", "lga_summaries", "buildings"):
        if table not in tables:
            report("FAIL" if table != "buildings" else "WARN", f"Table '{table}' does not exist")

    with engine.connect() as conn:
        if "states" in tables:
            check_states(conn)
        if "lga_summaries" in tables:
            check_lgas(conn)
        if "buildings" in tables:
            check_buildings(conn, has_summaries="lga_summaries" in tables)

    print(f"\nDone: {problems['FAIL']} FAIL, {problems['WARN']} WARN.")


def check_states(conn):
    n = scalar(conn, "SELECT count(*) FROM states")
    report("PASS" if n == EXPECTED_STATES else "WARN", f"states: {n} rows (expected {EXPECTED_STATES})")

    unknown = rows(conn, "SELECT state_id, name FROM states WHERE name = 'Unknown' OR state_id = 'Unknown'")
    if unknown:
        report("FAIL", "A state called 'Unknown' exists: some LGAs could not be matched to a state", unknown)


def check_lgas(conn):
    total = scalar(conn, "SELECT count(*) FROM lga_summaries")
    with_data = scalar(conn, "SELECT count(*) FROM lga_summaries WHERE total_buildings IS NOT NULL")
    report("PASS" if total == EXPECTED_LGAS else "WARN",
           f"lga_summaries: {total} rows (expected {EXPECTED_LGAS})")
    report("PASS" if with_data == total else "WARN",
           f"LGAs with building counts: {with_data}/{total} ({total - with_data} still missing)")

    unknown_state = rows(conn, """
        SELECT lga_id, lga, state FROM lga_summaries
        WHERE state = 'Unknown' OR state_id = 'Unknown' ORDER BY lga""")
    if unknown_state:
        report("FAIL", "LGAs assigned to state 'Unknown'", unknown_state)

    bad_sum = rows(conn, """
        SELECT lga, state, total_buildings,
               storey_1 + storey_2 + storey_3_plus + height_unknown AS parts
        FROM lga_summaries
        WHERE total_buildings IS NOT NULL
          AND total_buildings <> storey_1 + storey_2 + storey_3_plus + height_unknown""")
    report("FAIL" if bad_sum else "PASS",
           "storey_1 + storey_2 + storey_3_plus + height_unknown = total_buildings", bad_sum)

    negative = rows(conn, """
        SELECT lga, state FROM lga_summaries
        WHERE least(total_buildings, storey_1, storey_2, storey_3_plus, height_unknown) < 0""")
    report("FAIL" if negative else "PASS", "No negative counts", negative)

    partial = rows(conn, """
        SELECT lga, state FROM lga_summaries
        WHERE total_buildings IS NOT NULL
          AND (storey_1 IS NULL OR storey_2 IS NULL OR storey_3_plus IS NULL OR height_unknown IS NULL)""")
    report("FAIL" if partial else "PASS", "No half-filled count rows", partial)

    zero = rows(conn, "SELECT lga, state FROM lga_summaries WHERE total_buildings = 0")
    if zero:
        report("WARN", "LGAs with 0 buildings (check the boundary or data coverage)", zero)

    mismatch = rows(conn, """
        SELECT l.lga, l.state, s.name FROM lga_summaries l
        JOIN states s ON s.state_id = l.state_id WHERE l.state <> s.name""")
    report("FAIL" if mismatch else "PASS", "LGA state names match the states table", mismatch)

    high_unknown = rows(conn, """
        SELECT lga, state, height_unknown, total_buildings,
               round(100.0 * height_unknown / total_buildings, 1) AS pct
        FROM lga_summaries
        WHERE total_buildings > 0 AND height_unknown > 0.15 * total_buildings
        ORDER BY pct DESC""")
    if high_unknown:
        report("WARN", "LGAs where over 15% of buildings have no height (storey split less reliable)",
               high_unknown)

    dup_names = rows(conn, """
        SELECT lga, string_agg(state, ', ' ORDER BY state) FROM lga_summaries
        GROUP BY lga HAVING count(*) > 1 ORDER BY lga""")
    if dup_names:
        report("WARN", "LGA names used in more than one state (look these up by state or ID)", dup_names, 20)

    years = rows(conn, """
        SELECT coalesce(image_year, 'none'), count(*) FROM lga_summaries
        WHERE total_buildings IS NOT NULL GROUP BY 1 ORDER BY 1""")
    report("INFO", "Imagery year of the height data", years)

    national = conn.execute(text("""
        SELECT sum(total_buildings), sum(storey_1), sum(storey_2), sum(storey_3_plus), sum(height_unknown)
        FROM lga_summaries""")).fetchone()
    print(f"[INFO] National totals so far: total={national[0]} 1-storey={national[1]} "
          f"2-storey={national[2]} 3+={national[3]} unknown={national[4]}")

    compare_with_csv(conn)


def compare_with_csv(conn):
    """Database rows should match results/nigeria_lga_summary.csv exactly."""
    if not os.path.exists(SUMMARY_CSV):
        report("INFO", f"{SUMMARY_CSV} not found here; skipping database vs CSV comparison")
        return

    fields = ["total_buildings", "height_unknown", "storey_1", "storey_2", "storey_3_plus"]
    with open(SUMMARY_CSV, encoding="utf-8-sig", newline="") as f:
        csv_rows = {r["shapeID"].strip(): r for r in csv.DictReader(f)}

    db_rows = {
        r[0]: r[1:]
        for r in rows(conn, f"SELECT lga_id, {', '.join(fields)} FROM lga_summaries")
    }

    not_in_db = [(sid, r["lga"]) for sid, r in csv_rows.items() if sid not in db_rows]
    differs = []
    for sid, r in csv_rows.items():
        if sid in db_rows:
            expected = tuple(int(float(r[f])) for f in fields)
            if tuple(db_rows[sid]) != expected:
                differs.append((r["lga"], "csv", expected, "db", tuple(db_rows[sid])))

    report("FAIL" if not_in_db else "PASS",
           f"Every LGA in {SUMMARY_CSV} ({len(csv_rows)}) is in the database", not_in_db)
    report("FAIL" if differs else "PASS",
           "Database counts match the CSV (re-run import_summaries.py if not)", differs)


def check_buildings(conn, has_summaries):
    n = scalar(conn, "SELECT count(*) FROM buildings")
    print(f"[INFO] buildings: {n} rows")
    if not n:
        return

    no_id = scalar(conn, "SELECT count(*) FROM buildings WHERE lga_id IS NULL")
    if no_id:
        report("FAIL", f"{no_id} buildings have no lga_id. Their LGA name exists in more than one "
                       "state: re-import those CSVs with import_buildings.py --lga-id")

    per_lga = rows(conn, """
        SELECT lga_id, lga, count(*),
               sum((storey_class = 'storey_1')::int), sum((storey_class = 'storey_2')::int),
               sum((storey_class = 'storey_3_plus')::int), sum((storey_class = 'height_unknown')::int)
        FROM buildings GROUP BY lga_id, lga ORDER BY lga""")
    report("INFO", "Buildings per LGA: (lga_id, lga, total, 1-storey, 2-storey, 3+, unknown)",
           per_lga, 30)

    bad_class = rows(conn, """
        SELECT building_id, lga, median, storey_class FROM buildings
        WHERE storey_class <> CASE
            WHEN median IS NULL OR median <= 0 THEN 'height_unknown'
            WHEN median < :c1 THEN 'storey_1'
            WHEN median < :c2 THEN 'storey_2'
            ELSE 'storey_3_plus' END""", c1=CUT_1_TO_2, c2=CUT_2_TO_3)
    report("FAIL" if bad_class else "PASS",
           f"storey_class matches median height (cut-offs {CUT_1_TO_2} m / {CUT_2_TO_3} m)", bad_class)

    out_of_nigeria = scalar(conn, """
        SELECT count(*) FROM buildings
        WHERE latitude NOT BETWEEN 4 AND 14.5 OR longitude NOT BETWEEN 2.5 AND 15""")
    report("FAIL" if out_of_nigeria else "PASS", f"Coordinates inside Nigeria ({out_of_nigeria} outside)")

    dup_ids = rows(conn, """
        SELECT building_id, count(*), string_agg(lga, ', ') FROM buildings
        GROUP BY building_id HAVING count(*) > 1""")
    if dup_ids:
        report("WARN", "Same building stored under more than one LGA (boundary buildings)", dup_ids)

    if has_summaries:
        unknown_lga = rows(conn, """
            SELECT DISTINCT b.lga_id, b.lga FROM buildings b
            LEFT JOIN lga_summaries l ON l.lga_id = b.lga_id
            WHERE b.lga_id IS NOT NULL AND l.lga_id IS NULL""")
        report("FAIL" if unknown_lga else "PASS", "Every building's lga_id exists in lga_summaries",
               unknown_lga)

        vs_summary = rows(conn, """
            SELECT b.lga_id, l.lga, b.n AS building_rows, l.total_buildings
            FROM (SELECT lga_id, count(*) AS n FROM buildings
                  WHERE lga_id IS NOT NULL GROUP BY lga_id) b
            JOIN lga_summaries l ON l.lga_id = b.lga_id
            WHERE b.n <> coalesce(l.total_buildings, -1)""")
        report("WARN" if vs_summary else "PASS",
               "Building rows per LGA equal that LGA's total_buildings "
               "(differences are expected if the two were computed at different times)",
               vs_summary)


if __name__ == "__main__":
    main()
