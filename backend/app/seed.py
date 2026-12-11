"""Load Stockholm areas, SAMPLE energy readings, SAMPLE site listings and real listing files.

    python -m app.seed             # create tables and load everything
    python -m app.seed --reset     # drop everything first
    python -m app.seed --if-empty  # only load datasets that are still empty

The energy numbers and the listings in data/sample_listings.csv are synthetic
(source "synthetic-sample") so the UI has something to show. Real listing files
(app.power.ingest.LISTING_FILES, e.g. data/lokalguiden_high_power_en.csv) are loaded
on every run, --if-empty included; unchanged listings are skipped. Load other
listings with `python -m app.power.ingest`; see docs/site-power-schema.md.
"""
import argparse
import json
import math
import random
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.db import Base, SessionLocal, add_missing_columns, engine
from app.models import Area, EnergyReading, PowerFinding, Site, SitePower
from app.power.classifier import EXTRACTOR_VERSION
from app.power.ingest import load_listing_files, load_sample_listings, reclassify_all, refresh_todo, remove_listings
from app.power.master_sheet import excluded_urls
from app.carbon.run import assign_zones

SAMPLE_SOURCE = "synthetic-sample"


def load_areas(session: Session, geojson_path: Path) -> list[Area]:
    data = json.loads(geojson_path.read_text(encoding="utf-8"))
    areas = []
    for f in data["features"]:
        p = f["properties"]
        area = session.scalar(select(Area).where(Area.code == p["code"]))
        if area is None:
            area = Area(code=p["code"])
            session.add(area)
        area.name = p["name"]
        area.population = p.get("population")
        area.geometry = f["geometry"]
        areas.append(area)
    session.flush()
    return areas


def last_months(n: int, end: date) -> list[date]:
    y, m = end.year, end.month
    out = []
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def load_sample_readings(session: Session, areas: list[Area], months: int = 12, seed: int = 42) -> None:
    rng = random.Random(seed)
    periods = last_months(months, date.today())
    for area in areas:
        intensity = rng.uniform(0.7, 1.4)  # how energy-hungry this area is
        solar = rng.uniform(0.0, 0.08)  # share of demand met by local production at peak sun
        for period in periods:
            winter = 1 + 0.45 * math.cos(2 * math.pi * (period.month - 1) / 12)  # peaks in January
            summer = max(0.0, -math.cos(2 * math.pi * (period.month - 1) / 12))  # peaks in July
            consumption = (area.population or 0) * 550 * intensity * winter * rng.uniform(0.95, 1.05)
            production = consumption * solar * summer
            _upsert(session, area.id, period, consumption, production)


def _upsert(session: Session, area_id: int, period: date, consumption: float, production: float) -> None:
    r = session.scalar(
        select(EnergyReading).where(
            EnergyReading.area_id == area_id,
            EnergyReading.period == period,
            EnergyReading.source == SAMPLE_SOURCE,
        )
    )
    if r is None:
        r = EnergyReading(area_id=area_id, period=period, source=SAMPLE_SOURCE)
        session.add(r)
    r.consumption_kwh = round(consumption)
    r.production_kwh = round(production)


def seed_areas(session: Session, geojson_path: Path | None = None) -> None:
    areas = load_areas(session, geojson_path or config.DATA_DIR / "stockholm_districts.geojson")
    load_sample_readings(session, areas)
    session.commit()


def seed(session: Session, geojson_path: Path | None = None) -> None:
    seed_areas(session, geojson_path)
    load_sample_listings(session)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="drop all tables first")
    parser.add_argument("--if-empty", action="store_true", help="do nothing if any areas exist")
    args = parser.parse_args()
    if args.reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        if args.if_empty and session.query(Area).count():
            print("Areas already loaded; skipping.")
        else:
            seed_areas(session)
        if args.if_empty and session.query(Site).count():
            print("Sites already loaded; skipping sample listings.")
        else:
            load_sample_listings(session)
        print(f"Listing files: {load_listing_files(session)}")
        if removed := remove_listings(session, excluded_urls()):
            print(f"Removed {removed} excluded listings (data/master_overrides.csv)")
        stale = session.scalar(
            select(SitePower.site_id).where(SitePower.extractor_version != EXTRACTOR_VERSION).limit(1)
        ) or session.scalar(select(PowerFinding.id).where(PowerFinding.extractor_version != EXTRACTOR_VERSION).limit(1))
        if stale is not None:
            print(f"Rules changed (now version {EXTRACTOR_VERSION}): reclassified {reclassify_all(session)} listings")
        zl = assign_zones(session)
        session.commit()
        print(f"Grid zones: {zl.zoned} of {zl.sites} sites (offline, data/grid_zones_se.geojson)")
        if n_todo := refresh_todo(session):
            print(f"Worked out the data to-do list for {n_todo} sites")
        n = session.query(Area).count()
        r = session.query(EnergyReading).count()
        sites = session.query(Site).count()
    print(f"Database has {n} areas, {r} readings and {sites} sites ({engine.url.render_as_string(hide_password=True)})")


if __name__ == "__main__":
    main()
