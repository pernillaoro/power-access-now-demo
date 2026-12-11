from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_session
from app.schemas import AreaMetrics
from app.services import area_metrics

router = APIRouter(prefix="/api/stats", tags=["stats"])


@router.get("/ranking", response_model=list[AreaMetrics])
def ranking(
    period: date | None = None,
    limit: int = Query(5, ge=1, le=100),
    session: Session = Depends(get_session),
):
    """Areas with the highest need score first."""
    rows = [m for _, m in area_metrics(session, period) if m.need_score is not None]
    rows.sort(key=lambda m: m.need_score, reverse=True)
    return rows[:limit]
