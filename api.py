"""HTTP API: building counts by storey class, read from PostgreSQL.

The API only reads the database; it never runs Earth Engine. New or recomputed
LGAs show up after:
    python 01_extract.py --all          (or --state / --lga)
    python 03_merge_summaries.py
    python import_summaries.py

    python -m uvicorn api:app --port 8000     # docs at http://localhost:8000/docs
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy import func

from database import (
    SessionLocal,
    State,
    LGASummary,
    Building,
    initialize_database,
)


COUNT_FIELDS = [
    "total_buildings",
    "height_unknown",
    "storey_1",
    "storey_2",
    "storey_3_plus",
]


@asynccontextmanager
async def lifespan(_app):
    initialize_database()
    yield


app = FastAPI(
    title="LGA Storey Building Counts",
    lifespan=lifespan,
)


def get_session():
    return SessionLocal()


def get_state(session, state_ref):
    state = (
        session.query(State)
        .filter(
            (func.lower(State.state_id) == state_ref.lower())
            | (func.lower(State.name) == state_ref.lower())
        )
        .first()
    )

    if not state:
        raise HTTPException(
            status_code=404,
            detail=f"State not found: {state_ref}. See GET /states.",
        )

    return state


def serialize_counts(row):
    if row.total_buildings is None:
        return None

    return {
        "lga": row.lga,
        "state": row.state,
        "shapeID": row.lga_id,
        "image_year": row.image_year,
        "total_buildings": row.total_buildings,
        "height_unknown": row.height_unknown,
        "storey_1": row.storey_1,
        "storey_2": row.storey_2,
        "storey_3_plus": row.storey_3_plus,
    }


def serialize_lga(row):
    counts = serialize_counts(row)

    return {
        "state_id": row.state_id,
        "lga_id": row.lga_id,
        **(counts or {}),
    }


# --------------------------------------------------
# STATES
# --------------------------------------------------

@app.get("/states")
def list_states():
    session = get_session()

    try:
        results = (
            session.query(
                State,
                func.count(LGASummary.lga_id).label("lga_count"),
            )
            .outerjoin(
                LGASummary,
                State.state_id == LGASummary.state_id,
            )
            .group_by(State.state_id, State.name)
            .order_by(State.name)
            .all()
        )

        return [
            {
                "state_id": state.state_id,
                "state": state.name,
                "lga_count": lga_count,
            }
            for state, lga_count in results
        ]

    finally:
        session.close()


# --------------------------------------------------
# LGAS IN A STATE
# --------------------------------------------------

@app.get("/states/{state}/lgas")
def list_state_lgas(state: str):
    session = get_session()

    try:
        state_record = get_state(session, state)

        lgas = (
            session.query(LGASummary)
            .filter(LGASummary.state_id == state_record.state_id)
            .order_by(LGASummary.lga)
            .all()
        )

        return {
            "state_id": state_record.state_id,
            "state": state_record.name,
            "lgas": [
                {
                    "lga_id": row.lga_id,
                    "lga": row.lga,
                    "counts": serialize_counts(row),
                }
                for row in lgas
            ],
        }

    finally:
        session.close()


# --------------------------------------------------
# STATE SUMMARY
# --------------------------------------------------

@app.get("/states/{state}/summary")
def state_summary(state: str):
    session = get_session()

    try:
        state_record = get_state(session, state)

        lgas = (
            session.query(LGASummary)
            .filter(LGASummary.state_id == state_record.state_id)
            .order_by(LGASummary.lga)
            .all()
        )

        counted = [row for row in lgas if row.total_buildings is not None]
        missing = [row for row in lgas if row.total_buildings is None]

        totals = {
            field: sum(getattr(row, field) or 0 for row in counted)
            for field in COUNT_FIELDS
        }

        return {
            "state_id": state_record.state_id,
            "state": state_record.name,
            "lga_count": len(lgas),
            "lgas_counted": len(counted),
            "totals": totals,
            "lgas": [serialize_lga(row) for row in counted],
            "failed": [
                {
                    "lga_id": row.lga_id,
                    "lga": row.lga,
                    "error": "Summary not available in database",
                }
                for row in missing
            ],
        }

    finally:
        session.close()


# --------------------------------------------------
# ONE LGA IN A STATE
# --------------------------------------------------

@app.get("/states/{state}/lgas/{lga}")
def state_lga(state: str, lga: str):
    session = get_session()

    try:
        state_record = get_state(session, state)

        row = (
            session.query(LGASummary)
            .filter(
                LGASummary.state_id == state_record.state_id,
                (
                    func.lower(LGASummary.lga) == lga.lower()
                ) | (
                    func.lower(LGASummary.lga_id) == lga.lower()
                ),
            )
            .first()
        )

        if not row:
            raise HTTPException(404, f"LGA not found: {lga}")

        if row.total_buildings is None:
            raise HTTPException(
                404,
                f"No summary data available for {row.lga}",
            )

        return serialize_lga(row)

    finally:
        session.close()


# --------------------------------------------------
# LGA BY ID
# --------------------------------------------------

@app.get("/lgas/{lga_id}")
def lga_by_id(lga_id: str):
    session = get_session()

    try:
        row = session.get(LGASummary, lga_id)

        if not row:
            raise HTTPException(404, f"LGA ID not found: {lga_id}")

        if row.total_buildings is None:
            raise HTTPException(
                404,
                f"No summary data available for {row.lga}",
            )

        return serialize_lga(row)

    finally:
        session.close()


# --------------------------------------------------
# INDIVIDUAL BUILDINGS
# --------------------------------------------------

def resolve_lga_id(session, lga_id, lga, state):
    """Turn lga_id, or an LGA name (plus state if the name is ambiguous), into one LGA ID."""
    if lga_id:
        if not session.get(LGASummary, lga_id):
            raise HTTPException(404, f"LGA ID not found: {lga_id}")
        return lga_id

    if not lga:
        raise HTTPException(400, "Give lga_id, or lga (name), optionally with state.")

    query = session.query(LGASummary).filter(func.lower(LGASummary.lga) == lga.lower())
    if state:
        query = query.filter(LGASummary.state_id == get_state(session, state).state_id)
    matches = query.all()

    if not matches:
        raise HTTPException(404, f"LGA not found: {lga}")
    if len(matches) > 1:
        raise HTTPException(409, {
            "error": f"LGA name '{lga}' exists in more than one state. Add state=... or use lga_id.",
            "options": [
                {"lga_id": m.lga_id, "lga": m.lga, "state": m.state} for m in matches
            ],
        })
    return matches[0].lga_id


@app.get("/buildings")
def list_buildings(
    lga_id: str | None = None,
    lga: str | None = None,
    state: str | None = None,
    limit: int = 100,
    offset: int = 0,
):
    """Individual buildings in one LGA, by lga_id or by name (add state if the name is ambiguous)."""
    session = get_session()

    try:
        target = resolve_lga_id(session, lga_id, lga, state)
        rows = (
            session.query(Building)
            .filter(Building.lga_id == target)
            .order_by(Building.id)
            .offset(offset)
            .limit(min(max(limit, 1), 1000))
            .all()
        )

        return [
            {
                "building_id": row.building_id,
                "lga_id": row.lga_id,
                "lga": row.lga,
                "latitude": row.latitude,
                "longitude": row.longitude,
                "area_in_meters": row.area_in_meters,
                "confidence": row.confidence,
                "median": row.median,
                "storey_class": row.storey_class,
            }
            for row in rows
        ]

    finally:
        session.close()