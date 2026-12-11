"""Queries shared by the API routes."""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Area, EnergyReading
from app.schemas import AreaMetrics
from app.scoring import AreaPeriodInput, score_areas


def latest_period(session: Session) -> date | None:
    return session.scalar(select(func.max(EnergyReading.period)))


def list_periods(session: Session) -> list[date]:
    return list(session.scalars(select(EnergyReading.period).distinct().order_by(EnergyReading.period)))


def area_metrics(session: Session, period: date | None = None) -> list[tuple[Area, AreaMetrics]]:
    """Every area with its totals and need score for one period (latest by default)."""
    period = period or latest_period(session)
    areas = list(session.scalars(select(Area).order_by(Area.name)))

    totals: dict[int, tuple[float, float]] = {}
    if period is not None:
        q = (
            select(
                EnergyReading.area_id,
                func.sum(EnergyReading.consumption_kwh),
                func.sum(EnergyReading.production_kwh),
            )
            .where(EnergyReading.period == period)
            .group_by(EnergyReading.area_id)
        )
        totals = {area_id: (c or 0.0, p or 0.0) for area_id, c, p in session.execute(q)}

    scores = score_areas(
        [
            AreaPeriodInput(a.code, a.population, *totals[a.id])
            for a in areas
            if a.id in totals
        ]
    )

    out = []
    for a in areas:
        s = scores.get(a.code)
        c, p = totals.get(a.id, (None, None))
        out.append(
            (
                a,
                AreaMetrics(
                    code=a.code,
                    name=a.name,
                    population=a.population,
                    period=period if s else None,
                    consumption_kwh=c,
                    production_kwh=p,
                    net_demand_kwh=s.net_demand_kwh if s else None,
                    net_demand_per_capita_kwh=s.net_demand_per_capita_kwh if s else None,
                    need_score=s.need_score if s else None,
                ),
            )
        )
    return out
