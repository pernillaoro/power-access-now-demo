from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Area, EnergyReading
from app.schemas import AreaMetrics, ReadingIn, ReadingOut
from app.services import area_metrics, list_periods

router = APIRouter(prefix="/api", tags=["areas"])


@router.get("/periods", response_model=list[date])
def periods(session: Session = Depends(get_session)):
    return list_periods(session)


@router.get("/areas")
def areas_geojson(period: date | None = None, session: Session = Depends(get_session)):
    """All areas as a GeoJSON FeatureCollection, with metrics in `properties`."""
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": area.geometry, "properties": m.model_dump(mode="json")}
            for area, m in area_metrics(session, period)
        ],
    }


@router.get("/areas/{code}", response_model=AreaMetrics)
def area_detail(code: str, period: date | None = None, session: Session = Depends(get_session)):
    for area, m in area_metrics(session, period):
        if area.code == code:
            return m
    raise HTTPException(404, f"Unknown area {code!r}")


@router.get("/areas/{code}/readings", response_model=list[ReadingOut])
def area_readings(code: str, session: Session = Depends(get_session)):
    area = session.scalar(select(Area).where(Area.code == code))
    if area is None:
        raise HTTPException(404, f"Unknown area {code!r}")
    q = select(EnergyReading).where(EnergyReading.area_id == area.id).order_by(EnergyReading.period)
    return list(session.scalars(q))


@router.post("/readings", response_model=ReadingOut, status_code=201)
def add_reading(body: ReadingIn, session: Session = Depends(get_session)):
    """Add or replace one reading (same area, period and source = replace)."""
    area = session.scalar(select(Area).where(Area.code == body.area_code))
    if area is None:
        raise HTTPException(404, f"Unknown area {body.area_code!r}")
    period = body.period.replace(day=1)
    reading = session.scalar(
        select(EnergyReading).where(
            EnergyReading.area_id == area.id,
            EnergyReading.period == period,
            EnergyReading.source == body.source,
        )
    )
    if reading is None:
        reading = EnergyReading(area_id=area.id, period=period, source=body.source)
        session.add(reading)
    reading.consumption_kwh = body.consumption_kwh
    reading.production_kwh = body.production_kwh
    session.commit()
    return reading
