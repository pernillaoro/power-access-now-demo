"""
Grid carbon intensity for every site (docs/site-carbon-intensity-spec.md).

    python -m app.carbon.run              # zones for all sites, then fetch per zone and store
    python -m app.carbon.run --zones-only # only work out each site's zone (offline, no key needed)
    python -m app.carbon.run --dry-run    # fetch and print, write nothing
    python -m app.carbon.run --check-access  # what each key may call, per zone

Calls the Electricity Maps API once per zone and endpoint (Sweden: at most 4 × 2), never
per site. Every response is stored in carbon_raw; hourly values go to carbon_history
(no duplicates), current figures to zone_carbon. A failed zone keeps its last good
values and is marked stale. Writes output/carbon_YYYY-MM-DD.csv (Link + the spec's
columns) and prints the run log. Without a commercial plan the outputs are for
internal evaluation only (spec §9): the public API doesn't show them.
"""
from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import config
from app.carbon import entsoe, settings
from app.carbon.settings import ZONES, zone_name
from app.carbon.texts import ZoneFigures, classify, texts
from app.carbon.zones import zone_for
from app.db import Base, SessionLocal, add_missing_columns, engine
from app.models import CarbonHistory, CarbonRaw, Site, ZoneCarbon

OUTPUT_DIR = config.DATA_DIR.parent / "output"
# Returns (HTTP status, parsed JSON or None). Injected in tests.
Getter = Callable[[str, dict], tuple[int, dict | None]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def http_get(path: str, params: dict) -> tuple[int, dict | None]:
    url = f"{settings.API_URL}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"auth-token": settings.key_for(params["zone"]), "User-Agent": "EnergyAds/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, None


def fetch(get: Getter, session: Session | None, zone: str, endpoint: str, log: "RunLog") -> dict | None:
    """One call with up to 3 tries on 429/5xx; every response stored when a session is given."""
    params = {"zone": zone, "emissionFactorType": settings.EMISSION_FACTOR}
    for attempt in range(settings.MAX_RETRIES):
        status, body = get(f"carbon-intensity/{endpoint}", params)
        log.calls += 1
        if session is not None:
            session.add(CarbonRaw(zone=zone, endpoint=endpoint, fetched_at=utcnow(), status=status, body=body))
        if status == 200 and body:
            return body
        if status != 429 and status < 500:
            break
        time.sleep(2 ** attempt if get is http_get else 0)
    log.problems.append(f"{zone} {endpoint}: HTTP {status}")
    return None


def store_history(session: Session, zone: str, points: list[dict], basis: str | None = None) -> int:
    basis = basis or settings.EMISSION_FACTOR
    have = set(session.scalars(select(CarbonHistory.measured_at).where(
        CarbonHistory.zone == zone, CarbonHistory.emission_factor == basis)))
    added = 0
    for p in points:
        t = _parse_time(p.get("datetime"))
        if t is None or p.get("carbonIntensity") is None or t in have:
            continue
        session.add(CarbonHistory(zone=zone, measured_at=t, carbon_intensity=float(p["carbonIntensity"]),
                                  is_estimated=p.get("isEstimated"), emission_factor=basis))
        have.add(t)
        added += 1
    session.flush()
    return added


def long_term(session: Session, zone: str, basis: str | None = None) -> tuple[float | None, int]:
    since = utcnow() - timedelta(days=settings.LONG_TERM_DAYS)
    q = select(func.avg(CarbonHistory.carbon_intensity), func.min(CarbonHistory.measured_at)).where(
        CarbonHistory.zone == zone, CarbonHistory.emission_factor == (basis or settings.EMISSION_FACTOR),
        CarbonHistory.measured_at >= since)
    avg, first = session.execute(q).one()
    days = (utcnow() - first).days if first else 0
    return (float(avg) if avg is not None and days >= settings.LONG_TERM_MIN_DAYS else None), days


def figures(row: ZoneCarbon | None) -> ZoneFigures | None:
    if row is None:
        return None
    return ZoneFigures(row.zone, row.latest, row.latest_time, row.avg_24h, row.min_24h, row.max_24h,
                       row.avg_long_term, row.is_estimated)


@dataclass
class RunLog:
    calls: int = 0
    problems: list[str] = field(default_factory=list)
    zones: dict = field(default_factory=dict)
    sites: int = 0
    zoned: int = 0
    failed: int = 0
    source: str = ""

    def text(self) -> str:
        src = self.source or settings.SOURCE
        lines = [
            f"Source: {src} · plan: {settings.PLAN}" + ("" if settings.public(src) else " · internal evaluation – not for publication"),
            f"Emission factors: {settings.basis(src)} · calls: {self.calls}",
            f"Sites: {self.sites} · with a zone: {self.zoned} · no zone (no coordinates or outside Sweden): {self.failed}",
        ]
        for z, d in sorted(self.zones.items()):
            lines.append(f"  {z}: {d}")
        lines += [f"  problem: {p}" for p in self.problems]
        return "\n".join(lines)


def assign_zones(session: Session, log: RunLog | None = None) -> RunLog:
    log = log or RunLog()
    for site in session.scalars(select(Site)):
        site.grid_zone = zone_for(site.lat, site.lon)
        log.sites += 1
        log.zoned += site.grid_zone is not None
    log.failed = log.sites - log.zoned
    session.flush()
    return log


def fetch_entsoe(get_text: entsoe.TextGetter, session: Session, zone: str, log: "RunLog") -> tuple[dict | None, dict | None]:
    """One A75 call for the zone; returns (latest, history) in Electricity Maps' shape."""
    for attempt in range(settings.MAX_RETRIES):
        status, text = get_text(entsoe.params_for(zone, settings.ENTSOE_TOKEN, utcnow()))
        log.calls += 1
        session.add(CarbonRaw(zone=zone, endpoint="entsoe-A75", fetched_at=utcnow(), status=status,
                              body={"xml": text[:500_000]}))
        if status == 200:
            reason = entsoe.error_reason(text)
            if reason:
                log.problems.append(f"{zone} ENTSO-E: {reason}")
                return None, None
            points = entsoe.hourly(text)
            since = utcnow() - timedelta(hours=24)
            points = [p for p in points if _parse_time(p["datetime"]) >= since] or points[-24:]
            if not points:
                log.problems.append(f"{zone} ENTSO-E: no complete hour in the response")
                return None, None
            return points[-1], {"history": points}
        if status != 429 and status < 500:
            break
        time.sleep(2 ** attempt if get_text is entsoe.http_get_text else 0)
    log.problems.append(f"{zone} ENTSO-E: HTTP {status} {entsoe.error_reason(text) or ''}".strip())
    return None, None


def update_zone(session: Session, zone: str, get: Getter, log: RunLog,
                get_text: entsoe.TextGetter | None = None, source: str | None = None) -> None:
    source = source or settings.SOURCE
    row = session.get(ZoneCarbon, zone) or ZoneCarbon(zone=zone)
    session.add(row)
    basis = settings.basis(source)
    if source == "entsoe":
        latest, history = fetch_entsoe(get_text or entsoe.http_get_text, session, zone, log)
    else:
        latest = fetch(get, session, zone, "latest", log)
        history = fetch(get, session, zone, "history", log)
    if row.source not in (None, source):  # switched source: don't show the other source's figures
        row.latest = row.latest_time = row.avg_24h = row.min_24h = row.max_24h = row.is_estimated = None
    row.source = source
    if latest:
        row.latest, row.latest_time = latest.get("carbonIntensity"), _parse_time(latest.get("datetime"))
        row.is_estimated = latest.get("isEstimated")
    points = [p for p in (history or {}).get("history", []) if p.get("carbonIntensity") is not None]
    if points:
        store_history(session, zone, points, basis)
        values = [float(p["carbonIntensity"]) for p in points]
        row.avg_24h, row.min_24h, row.max_24h = sum(values) / len(values), min(values), max(values)
    row.avg_long_term, row.long_term_days = long_term(session, zone, basis)
    row.emission_factor = basis
    row.stale = not (latest and points)
    if latest or points:
        row.updated = utcnow()
    log.zones[zone] = {"latest": row.latest, "avg_24h": round(row.avg_24h) if row.avg_24h is not None else None,
                       "long_term": row.avg_long_term, "class": classify(figures(row)), "stale": row.stale}


def write_csv(session: Session, path: Path) -> int:
    zones = {z.zone: z for z in session.scalars(select(ZoneCarbon))}
    cols = ["Link", "Latitude", "Longitude", "Geocode quality", "Grid zone", "Grid zone name",
            "CI latest (gCO2eq/kWh)", "CI latest time (UTC)", "CI 24h avg (gCO2eq/kWh)", "CI 24h min / max",
            "CI long-term avg (gCO2eq/kWh)", "CI class", "CI estimated", "Carbon text (SV)", "Carbon text (EN)",
            "CI updated"]
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for site in session.scalars(select(Site).options(selectinload(Site.listings))):
            z = zones.get(site.grid_zone) if site.grid_zone else None
            f = figures(z)
            _, sv, en = texts(f, source=(z.source if z else None) or "electricitymaps")
            r = lambda v: "" if v is None else round(v)  # noqa: E731
            for listing in site.listings:
                w.writerow([
                    listing.url, site.lat or "", site.lon or "",
                    "failed" if site.grid_zone is None else (site.geo_precision or "source"),
                    site.grid_zone or "", zone_name(site.grid_zone) if site.grid_zone else "",
                    r(z.latest if z else None), z.latest_time.isoformat() + "Z" if z and z.latest_time else "",
                    r(z.avg_24h if z else None),
                    f"{r(z.min_24h)} / {r(z.max_24h)}" if z and z.min_24h is not None else "",
                    r(z.avg_long_term if z else None), classify(f) or "" if f else "",
                    "" if not z or z.is_estimated is None else ("yes" if z.is_estimated else "no"),
                    sv, en, date.today().isoformat(),
                ])
                n += 1
    return n


def run(session: Session, get: Getter = http_get, zones_only: bool = False, out: Path | None = None,
        commit: bool = True, get_text: entsoe.TextGetter | None = None, source: str | None = None) -> RunLog:
    source = source or settings.SOURCE
    log = RunLog()
    assign_zones(session, log)
    if zones_only:
        if commit:
            session.commit()
        return log
    log.source = source
    used = sorted({z for (z,) in session.execute(select(Site.grid_zone).where(Site.grid_zone.is_not(None)).distinct())})
    if source == "entsoe" and get_text is None and not settings.ENTSOE_TOKEN:
        log.problems.append("ENTSOE_TOKEN is not set: nothing fetched, last values kept")
    elif source != "entsoe" and get is http_get and not settings.any_key():
        log.problems.append("No Electricity Maps key set (ELECTRICITYMAPS_API_KEYS or _KEY): nothing fetched, last values kept")
    else:
        for zone in used:
            if source != "entsoe" and get is http_get and not settings.key_for(zone):
                log.problems.append(f"{zone}: no key: last values kept")
                continue
            update_zone(session, zone, get, log, get_text, source)
    if commit:
        session.commit()
    if out is not None:
        write_csv(session, out)
    return log


def check_access() -> None:
    """Print what each configured key may call, per zone (GET /zones lists the key's access)."""
    if settings.ENTSOE_TOKEN:
        for zone in ZONES:
            status, text = entsoe.http_get_text(entsoe.params_for(zone, settings.ENTSOE_TOKEN, utcnow()))
            reason = entsoe.error_reason(text) if status == 200 else f"HTTP {status}"
            n = len(entsoe.hourly(text)) if status == 200 and not reason else 0
            print(f"{zone} ENTSO-E: " + (f"OK, {n} complete hours" if n else f"no data ({reason or 'empty'})"))
    elif settings.SOURCE == "entsoe":
        print("ENTSOE_TOKEN is not set")
    keys = {**{z: settings.API_KEY for z in ZONES if settings.API_KEY}, **settings.API_KEYS}
    needed = {"carbon-intensity/latest", "carbon-intensity/history"}
    for zone in ZONES:
        key = keys.get(zone)
        if not key:
            print(f"{zone}: no key")
            continue
        req = urllib.request.Request(f"{settings.API_URL}/zones", headers={"auth-token": key, "User-Agent": "EnergyAds/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                access = set((json.loads(r.read().decode()).get(zone) or {}).get("access") or [])
        except urllib.error.HTTPError as e:
            print(f"{zone}: HTTP {e.code}")
            continue
        missing = needed - access
        print(f"{zone}: key …{key[-4:]} allows {sorted(access) or 'nothing for this zone'}"
              + (f"; missing {sorted(missing)}" if missing else "; OK"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zones-only", action="store_true", help="Only work out each site's zone (offline)")
    ap.add_argument("--dry-run", action="store_true", help="Fetch and print; write nothing")
    ap.add_argument("--check-access", action="store_true", help="Show what each key may call, per zone")
    args = ap.parse_args()
    if args.check_access:
        check_access()
        return
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        out = None if args.dry_run or args.zones_only else OUTPUT_DIR / f"carbon_{date.today().isoformat()}.csv"
        log = run(session, zones_only=args.zones_only, out=out, commit=not args.dry_run)
        if args.dry_run:
            session.rollback()
    print(log.text())
    if out:
        print(f"Wrote {out}")


if __name__ == "__main__":
    assert set(ZONES) == {"SE-SE1", "SE-SE2", "SE-SE3", "SE-SE4"}
    main()
