"""Sites ranked by how many 100 kW blocks a new user can draw today (docs/site-power-schema.md)."""
import csv
import io
import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, object_session, selectinload

from app import config
from app.db import get_session
from app.carbon import settings as carbon_settings
from app.carbon.run import figures
from app.carbon.settings import zone_name
from app.carbon.texts import classify, texts
from app.models import Listing, Site, SitePower, ZoneCarbon
from app.power.ingest import SAMPLE_SOURCE, IngestStats, ingest_listing, now
from app.power.todo import TASKS
from app.power.schemas import (
    Category, IngestResult, ListingIn, SiteCarbon, SiteDetail, SiteOut, SitePage, SitePowerOut, SiteStats,
    VerificationIn,
)

router = APIRouter(prefix="/api", tags=["sites"])


# ---- helpers -------------------------------------------------------------------
def require_admin(authorization: str | None = Header(default=None)) -> None:
    if not config.ADMIN_TOKEN:
        raise HTTPException(403, "Writes are disabled: set ADMIN_TOKEN on the server.")
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token, config.ADMIN_TOKEN):
        raise HTTPException(401, "Missing or wrong bearer token.")


def _newest(site: Site, attr: str):
    """The value from the most recently published listing that has one."""
    ranked = sorted(site.listings, key=lambda l: (l.published_on is not None, l.published_on or l.first_seen.date()), reverse=True)
    return next((getattr(l, attr) for l in ranked if getattr(l, attr)), None)


def to_out(site: Site, rank: int | None = None) -> SiteOut:
    sources = sorted({l.source for l in site.listings})
    return SiteOut(
        id=site.id,
        rank=rank,
        address=site.address,
        city=site.city,
        lat=site.lat,
        lon=site.lon,
        geo_precision=site.geo_precision,
        property_types=site.property_types or [],
        is_industrial=site.is_industrial,
        deal_type=site.deal_type,
        size_min_m2=site.size_min_m2,
        size_max_m2=site.size_max_m2,
        area_name=site.area_name,
        landlord=_newest(site, "landlord"),
        published_on=_newest(site, "published_on"),
        summary=_newest(site, "summary"),
        note=_newest(site, "note"),
        listing_count=len(site.listings),
        url=site.listings[0].url if site.listings else None,
        sources=sources,
        is_sample=bool(sources) and sources == [SAMPLE_SOURCE],
        power=SitePowerOut.model_validate(site.power, from_attributes=True) if site.power else None,
        power_flags=sorted({f for l in site.listings for f in (l.power_flags or [])}),
        todo=site.todo or [],
        missing=site.missing or [],
        todo_note=site.todo_note,
        grid_zone=site.grid_zone,
        carbon=site_carbon(site),
    )


def zone_carbon(session: Session) -> dict[str, ZoneCarbon]:
    """Zone figures, read once per request (cached on the session)."""
    if "zone_carbon" not in session.info:
        session.info["zone_carbon"] = {z.zone: z for z in session.scalars(select(ZoneCarbon))}
    return session.info["zone_carbon"]


def carbon_out(row: ZoneCarbon) -> SiteCarbon:
    f = figures(row)
    _, sv, en = texts(f, source=row.source or "electricitymaps")
    return SiteCarbon(zone_name=zone_name(row.zone), source=row.source, ci_class=classify(f), latest=row.latest, avg_24h=row.avg_24h,
                      avg_long_term=row.avg_long_term, is_estimated=row.is_estimated, stale=row.stale,
                      updated=row.updated, text_en=en, text_sv=sv)


def site_carbon(site: Site) -> SiteCarbon | None:
    session = object_session(site)
    row = zone_carbon(session).get(site.grid_zone) if session and site.grid_zone else None
    return carbon_out(row) if row and carbon_settings.public(row.source or "electricitymaps") else None


def filtered(
    category: Category | None,
    expansion: bool | None,
    industrial_only: bool,
    city: str | None,
    min_kw: float | None,
    include_sample: bool,
):
    q = select(Site).join(SitePower).options(selectinload(Site.listings), selectinload(Site.power))
    if category:
        q = q.where(SitePower.category == category)
    if expansion is not None:
        q = q.where(SitePower.expansion_mentioned == expansion)
    if industrial_only:
        q = q.where(Site.is_industrial.is_(True))
    if city:
        q = q.where(func.lower(Site.city) == city.lower())
    if min_kw is not None:
        q = q.where(SitePower.available_kw >= min_kw)
    if not include_sample:
        real = select(Listing.site_id).where(Listing.source != SAMPLE_SOURCE)
        q = q.where(Site.id.in_(real))
    return q


class Filters:
    """Query parameters shared by the list endpoints."""

    def __init__(
        self,
        expansion: bool | None = Query(None, description="true = only sites that mention expansion; false = only those that don't"),
        industrial_only: bool = Query(False, description="Only warehouses, workshops, logistics, production, industrial land"),
        city: str | None = Query(None, description="Exact city/area name, case-insensitive"),
        include_sample: bool = Query(True, description="Include synthetic sample listings"),
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ):
        self.expansion, self.industrial_only, self.city = expansion, industrial_only, city
        self.include_sample, self.limit, self.offset = include_sample, limit, offset


def page(session: Session, q, f: Filters, ranked: bool = False) -> SitePage:
    total = session.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    sites = session.scalars(q.limit(f.limit).offset(f.offset)).unique().all()
    return SitePage(
        total=total,
        items=[to_out(s, rank=f.offset + i + 1 if ranked else None) for i, s in enumerate(sites)],
    )


# ---- read endpoints ------------------------------------------------------------------
@router.get("/sites/ranking", response_model=SitePage)
def ranking(f: Filters = Depends(), session: Session = Depends(get_session)):
    """Sites with at least one full 100 kW block available today, highest exact kW first."""
    q = filtered("available_now", f.expansion, f.industrial_only, f.city, None, f.include_sample)
    q = q.order_by(SitePower.available_kw.desc(), Site.id)
    return page(session, q, f, ranked=True)


@router.get("/sites/needs-verification", response_model=SitePage)
def needs_verification(f: Filters = Depends(), session: Session = Depends(get_session)):
    """Sites that mention a connection, transformer, fuse or unspecified/future capacity only."""
    q = filtered("needs_verification", f.expansion, f.industrial_only, f.city, None, f.include_sample)
    q = q.order_by(SitePower.connection_kw.desc().nulls_last(), Site.id)
    return page(session, q, f)


@router.get("/sites", response_model=SitePage)
def list_sites(
    category: Category | None = None,
    min_kw: float | None = Query(None, ge=0, description="Minimum kW available today"),
    f: Filters = Depends(),
    session: Session = Depends(get_session),
):
    """All sites with a power signal, any category. Ordered by category, then available kW."""
    order = {"available_now": 0, "below_threshold": 1, "needs_verification": 2, "excluded": 3}
    q = filtered(category, f.expansion, f.industrial_only, f.city, min_kw, f.include_sample)
    q = q.order_by(case(order, value=SitePower.category), SitePower.available_kw.desc().nulls_last(), Site.id)
    return page(session, q, f)


@router.get("/sites/geojson")
def sites_geojson(
    category: Category | None = None,
    f: Filters = Depends(),
    session: Session = Depends(get_session),
):
    """Sites with coordinates as a GeoJSON FeatureCollection (all matches, no paging)."""
    q = filtered(category, f.expansion, f.industrial_only, f.city, None, f.include_sample).where(Site.lat.is_not(None))
    features = []
    for s in session.scalars(q).unique():
        props = to_out(s).model_dump(mode="json")
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [s.lon, s.lat]}, "properties": props})
    return {"type": "FeatureCollection", "features": features}


@router.get("/sites/other-points")
def other_points(session: Session = Depends(get_session)):
    """Stored sites with coordinates but no power signal (or only solar/charger mentions),
    as compact points for a map layer: [id, lon, lat, size m² or null, label]."""
    with_power = select(SitePower.site_id).where(SitePower.category != "excluded")
    samples = select(Listing.site_id).where(Listing.source == SAMPLE_SOURCE)
    q = select(Site.id, Site.lon, Site.lat, Site.size_max_m2, Site.size_min_m2, Site.address, Site.area_name, Site.city).where(
        Site.lat.is_not(None), Site.id.not_in(with_power), Site.id.not_in(samples))
    items = [
        [r.id, round(r.lon, 5), round(r.lat, 5), r.size_max_m2 or r.size_min_m2,
         " · ".join(x for x in (r.address, r.area_name or r.city) if x)]
        for r in session.execute(q)
    ]
    return {"total": len(items), "items": items}


@router.get("/sites/stats", response_model=SiteStats)
def stats(session: Session = Depends(get_session)):
    by_cat = dict(session.execute(select(SitePower.category, func.count()).group_by(SitePower.category)).all())
    return SiteStats(
        sites=sum(by_cat.values()),
        by_category={c: by_cat.get(c, 0) for c in ("available_now", "below_threshold", "needs_verification", "excluded")},
        expansion_mentioned=session.scalar(select(func.count()).where(SitePower.expansion_mentioned.is_(True))) or 0,
        industrial_sites=session.scalar(
            select(func.count()).select_from(Site).join(SitePower).where(Site.is_industrial.is_(True))
        ) or 0,
        listings=session.scalar(select(func.count()).select_from(Listing)) or 0,
        last_seen=session.scalar(select(func.max(Listing.last_seen))),
        stored_sites=session.scalar(select(func.count()).select_from(Site)) or 0,
        todo=todo_counts(session),
    )


def todo_counts(session: Session) -> dict[str, int]:
    counts = dict.fromkeys(TASKS, 0)
    for (todo,) in session.execute(select(Site.todo)):
        for t in todo or []:
            counts[t] = counts.get(t, 0) + 1
    return counts


WORKLIST_COLUMNS = (
    "id", "todo", "missing", "todo_note", "address", "city", "area_name", "lat", "lon", "size_min_m2", "size_max_m2",
    "deal_type", "category", "available_kw", "connection_kw", "fuse_amps", "power_flags", "sources", "url",
)


@router.get("/worklist", response_model=SitePage)
def worklist(
    task: Literal["verify", "complete", "extrapolate"] | None = Query(None, description="Only sites needing this task"),
    missing: str | None = Query(None, description="Only sites missing this field, e.g. coordinates"),
    format: Literal["json", "csv"] = "json",
    limit: int = Query(100, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    """Sites that still need data work, power signals first (largest figure first), then by size.

    Covers every stored site, also those with no power signal (they aren't in the other lists).
    `format=csv` downloads the page as a spreadsheet to fill in."""
    rows = session.execute(
        select(Site.id, Site.todo, Site.missing, SitePower.available_kw, SitePower.connection_kw, SitePower.fuse_amps,
               Site.size_max_m2).outerjoin(SitePower)
    ).all()
    keep = [r for r in rows if r.todo and (task is None or task in r.todo) and (missing is None or missing in (r.missing or []))]
    keep.sort(key=lambda r: (
        -(r.available_kw or r.connection_kw or (r.fuse_amps or 0) * 0.658 or 0),
        -(r.size_max_m2 or 0), r.id,
    ))
    ids = [r.id for r in keep[offset:offset + limit]]
    by_id = {s.id: s for s in session.scalars(
        select(Site).where(Site.id.in_(ids)).options(selectinload(Site.listings), selectinload(Site.power))
    )}
    items = [to_out(by_id[i]) for i in ids]
    if format == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=WORKLIST_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for s in items:
            d = s.model_dump(mode="json")
            p = d.pop("power") or {}
            d.update({k: p.get(k) for k in ("category", "available_kw", "connection_kw", "fuse_amps")})
            for k in ("todo", "missing", "power_flags", "sources"):
                d[k] = "; ".join(d[k])
            w.writerow(d)
        name = f"worklist-{task or 'all'}.csv"
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return SitePage(total=len(keep), items=items)


def load_site(session: Session, site_id: int) -> Site:
    site = session.scalar(
        select(Site).where(Site.id == site_id)
        .options(selectinload(Site.listings).selectinload(Listing.findings), selectinload(Site.power))
    )
    if site is None:
        raise HTTPException(404, f"No site {site_id}")
    return site


def to_detail(site: Site) -> SiteDetail:
    return SiteDetail(
        **to_out(site).model_dump(),
        listings=[
            {"source": l.source, "url": l.url, "first_seen": l.first_seen, "last_seen": l.last_seen,
             "published_on": l.published_on, "landlord": l.landlord, "summary": l.summary, "note": l.note}
            for l in site.listings
        ],
        findings=[
            {"kind": f.kind, "value": f.value, "unit": f.unit, "value_kw": f.value_kw,
             "expansion_mode": f.expansion_mode, "sentence": f.sentence, "listing_url": l.url}
            for l in site.listings for f in l.findings
        ],
    )


@router.get("/sites/{site_id}", response_model=SiteDetail)
def site_detail(site_id: int, session: Session = Depends(get_session)):
    """One site with its listings and every power statement found (the evidence)."""
    return to_detail(load_site(session, site_id))


@router.get("/carbon/zones", response_model=list[SiteCarbon])
def carbon_zones(authorization: str | None = Header(default=None), session: Session = Depends(get_session)):
    """Grid carbon intensity per zone. ENTSO-E figures are public; Electricity Maps figures only
    on a commercial plan, otherwise behind ADMIN_TOKEN (docs/site-carbon-intensity-spec.md §9)."""
    rows = sorted(zone_carbon(session).values(), key=lambda z: z.zone)
    if not all(carbon_settings.public(z.source or "electricitymaps") for z in rows):
        require_admin(authorization)
    return [carbon_out(z) for z in rows]


# ---- write endpoints (need ADMIN_TOKEN) -----------------------------------------------------
@router.post("/listings", response_model=IngestResult, dependencies=[Depends(require_admin)])
def add_listings(body: list[ListingIn], session: Session = Depends(get_session)):
    """Add or update listings (e.g. from a scraper); their sites are reclassified."""
    stats = IngestStats()
    ids = [ingest_listing(session, item.model_dump(), stats).id for item in body]
    session.commit()
    return IngestResult(new=stats.new, updated=stats.updated, unchanged=stats.unchanged, site_ids=list(dict.fromkeys(ids)))


@router.patch("/sites/{site_id}/verification", response_model=SiteDetail, dependencies=[Depends(require_admin)])
def verify_site(site_id: int, body: VerificationIn, session: Session = Depends(get_session)):
    """Record what was confirmed with the owner or grid operator. Doesn't change the listing-based result."""
    site = load_site(session, site_id)
    if site.power is None:
        raise HTTPException(409, "This site has no power classification to verify.")
    site.power.verified_kw = body.verified_kw
    site.power.verified_note = body.note
    site.power.verified_at = now() if (body.verified_kw is not None or body.note) else None
    session.commit()
    return to_detail(load_site(session, site_id))
