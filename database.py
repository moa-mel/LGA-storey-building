import os

from dotenv import load_dotenv
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Float,
    ForeignKey,
    UniqueConstraint,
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
    lga = Column(String, nullable=False, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    area_in_meters = Column(Float)
    confidence = Column(Float)
    median = Column(Float)
    storey_class = Column(String, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("building_id", "lga", name="uq_building_lga"),
    )


def initialize_database():
    Base.metadata.create_all(bind=engine)