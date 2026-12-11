"""News signals (app/news): places where a large electricity user is closing or cutting
back. Leads from the news, not verified connections."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import NewsSignal
from app.routers.sites import require_admin

router = APIRouter(prefix="/api", tags=["news"])


class NewsSignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    place: str
    lat: float | None
    lon: float | None
    grid_zone: str | None
    kind: str | None
    what: str | None
    power_text: str | None
    power_short: str | None
    amps: float | None
    mw: float | None
    power_words: bool
    heavy: bool
    area_text: str | None
    area_m2: float | None
    availability: str
    status: str | None
    actor: str | None
    event_date: str | None
    source_name: str | None
    source_url: str | None
    sources: list[str]
    score: int
    level: str
    site_id: int | None
    review: str
    flags: list[str] | None
    origin: str | None
    org_number: str | None
    note: str | None
    first_seen: datetime
    last_seen: datetime


class ReviewIn(BaseModel):
    review: Literal["new", "checked", "rejected"]


@router.get("/news-signals", response_model=list[NewsSignalOut])
def news_signals(include_rejected: bool = False, session: Session = Depends(get_session)):
    """Every news signal, highest score first. Rejected ones only on request."""
    q = select(NewsSignal).order_by(NewsSignal.score.desc(), NewsSignal.event_date.desc())
    if not include_rejected:
        q = q.where(NewsSignal.review != "rejected")
    return session.scalars(q).all()


@router.post("/news-signals/{signal_id}/review", response_model=NewsSignalOut, dependencies=[Depends(require_admin)])
def review_signal(signal_id: int, body: ReviewIn, session: Session = Depends(get_session)):
    """Mark a signal checked (someone looked into it) or rejected (not a real lead)."""
    sig = session.get(NewsSignal, signal_id)
    if sig is None:
        raise HTTPException(404, "No such news signal.")
    sig.review = body.review
    session.commit()
    return sig
