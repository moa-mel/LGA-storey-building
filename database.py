import os

from dotenv import load_dotenv
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Float,
    ForeignKey,
    Index,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing from .env")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)

Base = declarative_base()


class State(Base):
    __tablename__ = "states"

    state_id = Column(String, primary_key=True)
    name = Column(String, nullable=False, unique=True)


class LGASummary(Base):
    __tablename__ = "lga_summaries"

    lga_id = Column(String, primary_key=True)
    lga = Column(String, nullable=False, index=True)

    state_id = Column(
        String,
        ForeignKey("states.state_id"),
        nullable=False,
        index=True,
    )

    state = Column(String, nullable=False)
    image_year = Column(String)

    total_buildings = Column(Integer)
    height_unknown = Column(Integer)
    storey_1 = Column(Integer)
    storey_2 = Column(Integer)
    storey_3_plus = Column(Integer)


class Building(Base):
    __tablename__ = "buildings"

    id = Column(Integer, primary_key=True)
    building_id = Column(String, nullable=False)
    # LGA names are not unique across states (e.g. Surulere: Lagos and Oyo), so
    # buildings are tied to an LGA by its geoBoundaries shapeID. `lga` is the name, for display.
    lga_id = Column(String, index=True)
    lga = Column(String, nullable=False, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    area_in_meters = Column(Float)
    confidence = Column(Float)
    median = Column(Float)
    storey_class = Column(String, nullable=False, index=True)

    __table_args__ = (
        Index("uq_building_lga_id", "building_id", "lga_id", unique=True),
    )


def _upgrade_buildings_table(connection):
    """Bring a buildings table created before lga_id existed up to date. Safe to re-run."""
    connection.execute(text("ALTER TABLE buildings ADD COLUMN IF NOT EXISTS lga_id VARCHAR"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_buildings_lga_id ON buildings (lga_id)"))
    connection.execute(text("ALTER TABLE buildings DROP CONSTRAINT IF EXISTS uq_building_lga"))
    connection.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_building_lga_id ON buildings (building_id, lga_id)"
    ))
    # Fill lga_id on old rows, only where the LGA name belongs to exactly one LGA.
    connection.execute(text("""
        UPDATE buildings b
        SET lga_id = l.lga_id
        FROM lga_summaries l
        WHERE b.lga_id IS NULL
          AND lower(b.lga) = lower(l.lga)
          AND (SELECT count(*) FROM lga_summaries x WHERE lower(x.lga) = lower(l.lga)) = 1
    """))


def initialize_database():
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        _upgrade_buildings_table(connection)