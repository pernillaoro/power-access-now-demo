from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class ReadingIn(BaseModel):
    area_code: str
    period: date
    consumption_kwh: float = Field(ge=0)
    production_kwh: float = Field(default=0, ge=0)
    source: str = "manual"


class ReadingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    period: date
    consumption_kwh: float
    production_kwh: float
    source: str


class AreaMetrics(BaseModel):
    code: str
    name: str
    population: int | None
    period: date | None
    consumption_kwh: float | None
    production_kwh: float | None
    net_demand_kwh: float | None
    net_demand_per_capita_kwh: float | None
    need_score: float | None = Field(
        description="0 = lowest need in the city, 100 = highest, for the chosen period"
    )
