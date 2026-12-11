"""How "need for energy" is scored.

This is the main thing the team will change. It lives in one function so a
new method can be swapped in and tested in one place.

Current method:
  net demand   = consumption - local production
  per capita   = net demand / population
  need score   = per capita, scaled 0-100 across the areas in the same period
"""
from dataclasses import dataclass


@dataclass
class AreaPeriodInput:
    code: str
    population: int | None
    consumption_kwh: float
    production_kwh: float


@dataclass
class AreaScore:
    code: str
    net_demand_kwh: float
    net_demand_per_capita_kwh: float | None
    need_score: float | None


def score_areas(rows: list[AreaPeriodInput]) -> dict[str, AreaScore]:
    per_capita: dict[str, float | None] = {}
    for r in rows:
        net = r.consumption_kwh - r.production_kwh
        per_capita[r.code] = net / r.population if r.population else None

    known = [v for v in per_capita.values() if v is not None]
    lo, hi = (min(known), max(known)) if known else (0.0, 0.0)

    def scale(v: float | None) -> float | None:
        if v is None:
            return None
        if hi == lo:
            return 50.0
        return round(100 * (v - lo) / (hi - lo), 1)

    return {
        r.code: AreaScore(
            code=r.code,
            net_demand_kwh=r.consumption_kwh - r.production_kwh,
            net_demand_per_capita_kwh=per_capita[r.code],
            need_score=scale(per_capita[r.code]),
        )
        for r in rows
    }
