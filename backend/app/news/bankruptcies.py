"""Bankruptcies and liquidations from Bolagsverket as news signals (scraping/bankrupcyScraper).

    python -m app.news.bankruptcies              # load the newest scraper output into news_signals
    python -m app.news.bankruptcies --fetch      # first rerun the scraper if Bolagsverket has a new file

The scraper (by Nora Attby) reads Bolagsverket's open bulk file of companies, keeps recent
bankruptcies and liquidations (konkurs_watch.py), scores each company's physical footprint
from its annual report (site_footprint.py) and grades whether it had property the estate will
sell or vacate (acquirable_property.py). Bolagsverket publishes the file about weekly, so
--fetch checks its Last-Modified date (a HEAD request) and only then runs the chain.

What reaches the map (it is public):
  * companies with a medium or large footprint, or owned / fitted-out property, that are
    placed; housing co-ops and other residential property are left out
  * placed at the property when the scraper found it (annual report, company name); at the
    registered address when that is a plain company address (flag "registered_address");
    otherwise, for c/o, law firm, box or "report signed in" addresses, at the town centre
    only (flag "town_only"). c/o names and contact hints are never stored.
Merges with a news signal about the same company (app.news.run.store).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.carbon.zones import zone_for
from app.models import NewsSignal
from app.news import run as news_run
from app.news import signals as ns
from app.power.master_sheet import nominatim

REPO_SCRAPER = config.DATA_DIR.parent / "scraping" / "bankrupcyScraper"
SCRAPER_DIR = Path(os.getenv("BANKRUPTCY_SCRAPER_DIR", REPO_SCRAPER))  # the scripts (and Nora's committed out/)
WORK_DIR = Path(os.getenv("BANKRUPTCY_WORK_DIR", REPO_SCRAPER))  # data/, out/, caches (a volume on the server)
BULK_URL = "https://vardefulla-datamangder.bolagsverket.se/bolagsverket/bolagsverket_bulkfil.zip"
STAMP = ".bulk_last_modified"

RESIDENTIAL = re.compile(r"residential|housing", re.I)
HEAVY_USE = {"manufacturing", "industrial premises"}
# "(likely c/o Advokatfirman X)", "c/o Firstname Lastname": who receives the company's mail can be
# a private person, so no c/o part is ever stored.
CO = re.compile(r"\s*\((?:likely )?c/o [^)]*\)|\bc/o [^,;.)]*", re.I)


def no_co(text: str | None) -> str:
    return re.sub(r"\s{2,}", " ", CO.sub("", text or "")).strip()
TRUSTED_ADDRESS = re.compile(r"^(SCB|company address, SCB)$")


@dataclass
class LoadReport:
    files: list[str] = field(default_factory=list)
    companies: int = 0
    skipped_residential: int = 0
    skipped_unplaced: int = 0
    new: int = 0
    updated: int = 0
    merged_with_news: int = 0

    def text(self) -> str:
        return (f"Files: {', '.join(self.files) or 'none'}\nCompanies considered: {self.companies} · "
                f"left out: residential {self.skipped_residential}, not placed {self.skipped_unplaced}\n"
                f"Signals new: {self.new} · updated: {self.updated} · merged with a news signal: {self.merged_with_news}")


# ---- refresh: rerun the scraper when Bolagsverket has a new file ---------------------------------------
def bulk_last_modified() -> str | None:
    req = urllib.request.Request(BULK_URL, method="HEAD", headers={"User-Agent": "EnergyAds/0.1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.headers.get("Last-Modified")


def refresh(work: Path = WORK_DIR, scripts: Path = SCRAPER_DIR, run=subprocess.run, last_modified=bulk_last_modified) -> str:
    """Rerun konkurs_watch -> site_footprint -> acquirable_property when the bulk file changed."""
    stamp = work / STAMP
    current = last_modified()
    if current and stamp.exists() and stamp.read_text().strip() == current:
        return f"Bolagsverket file unchanged ({current}): scraper not rerun"
    (work / "out").mkdir(parents=True, exist_ok=True)
    (work / "data" / "scb_bulkfil.zip").unlink(missing_ok=True)  # same weekly cycle: fetch it fresh
    py = [sys.executable]
    run(py + [str(scripts / "konkurs_watch.py"), "--url", BULK_URL, "--days", "30", "--out-dir", "out"], cwd=work, check=True)
    events = newest(work / "out", "konkurs_events_*.jsonl")
    run(py + [str(scripts / "site_footprint.py"), "--events", str(events), "--out-dir", "out"], cwd=work, check=True)
    sites = newest(work / "out", "sites_*.jsonl")
    run(py + [str(scripts / "acquirable_property.py"), "--sites", str(sites), "--out-dir", "out"], cwd=work, check=True)
    (work / "data" / "bolagsverket_bulkfil.download").unlink(missing_ok=True)  # 250 MB, not needed again
    if current:
        stamp.write_text(current)
    return f"Scraper rerun for the Bolagsverket file of {current}"


def newest(folder: Path, pattern: str) -> Path | None:
    files = sorted(folder.glob(pattern))
    return files[-1] if files else None


def latest_outputs(dirs: list[Path]) -> tuple[Path | None, Path | None]:
    """The newest sites_<date>.jsonl across the folders, and its acquirable details."""
    sites = sorted((p for d in dirs for p in d.glob("sites_*.jsonl")), key=lambda p: p.name)
    if not sites:
        return None, None
    s = sites[-1]
    details = s.with_name(s.name.replace("sites_", "acquirable_").replace(".jsonl", "_details.jsonl"))
    return s, details if details.exists() else None


def read_jsonl(path: Path | None) -> list[dict]:
    if not path:
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---- load: scraper rows -> news signals ------------------------------------------------------------
def _msek(v) -> str | None:
    return None if not v else f"{v / 1e6:.1f}".replace(".", ",") + " MSEK"


def town(name: str | None) -> str:
    name = (name or "").strip()
    return name.title() if name.isupper() else name


def placement(row: dict, where: news_run.Places) -> tuple[float | None, float | None, list[str]]:
    """Where to put the pin, and how sure we are (see the module docstring)."""
    lat, lon = row.get("lat"), row.get("lon")
    if lat is None or lon is None:
        return None, None, []
    if row.get("location_type") == "asset":
        return lat, lon, []
    if TRUSTED_ADDRESS.match(row.get("address_source") or ""):
        return lat, lon, ["registered_address"]
    tlat, tlon = where(town(row.get("city")))
    return tlat, tlon, ["town_only"]


def to_signal(row: dict, footprint: dict | None) -> dict:
    bankrupt = row.get("event_type") == "BANKRUPTCY_DECLARED"
    fp = footprint or row
    cls = fp.get("footprint_class")
    use = row.get("property_use") or ""
    parts = [f"{'Konkurs' if bankrupt else 'Likvidation'} {row.get('event_date') or ''}".strip() + "."]
    owned = _msek(row.get("buildings_land_sek"))
    if owned:
        parts.append(f"Byggnader/mark i bokslutet: {owned}.")
    if _msek(row.get("machinery_sek")):
        parts.append(f"Maskiner: {_msek(row.get('machinery_sek'))}.")
    if row.get("employees"):
        parts.append(f"{int(row['employees'])} anställda.")
    if use:
        parts.append(f"Verksamhet: {use}.")
    grid = row.get("spare_mw_text") or row.get("grid_note")
    tier = row.get("property_tier")
    note = no_co("; ".join(x for x in [
        *(fp.get("footprint_reasons") or []), *(row.get("evidence_reasons") or []),
        f"Grid: {row['grid_owner']}" if row.get("grid_owner") else None,
        f"Next step: {row['next_step']}" if row.get("next_step") else None,
    ] if x))
    return {
        "name": row.get("name") or "", "actor": row.get("name") or "", "place": town(row.get("city")),
        "kind": "Konkurs" if bankrupt else "Nedläggning", "availability": "konkurs" if bankrupt else "nedlaggning",
        "what": " ".join(parts), "power_text": "Ingen eluppgift i källan",
        "power_short": {"large": "Stort fotavtryck", "medium": "Medelstort fotavtryck"}.get(cls, ""),
        "amps": None, "mw": None, "power_words": False,
        "heavy": cls == "large" or use in HEAVY_USE, "area_text": "", "area_m2": None,
        "status": no_co(f"{row.get('grid_owner') or 'Nätägare'}: {grid}" if grid else "")[:255],
        "date": row.get("event_date") or "", "source_name": "Bolagsverket", "source_url": "",
        "sources": [], "_bonus": (10 if tier == 1 else 0) + (10 if cls == "medium" else 0),
        "_note": note, "_org": row.get("org_number_formatted") or row.get("org_number"),
    }


def load(session: Session, dirs: list[Path] | None = None, geocode=nominatim) -> LoadReport:
    report = LoadReport()
    dirs = dirs or [WORK_DIR / "out", SCRAPER_DIR / "out"]
    sites_path, details_path = latest_outputs(dirs)
    if sites_path is None:
        return report
    report.files = [p.name for p in (sites_path, details_path) if p]
    sites = {r["org_number"]: r for r in read_jsonl(sites_path)}
    details = {r["org_number"]: r for r in read_jsonl(details_path)}
    # Candidates: a medium/large footprint, or property the estate will sell or vacate.
    orgs = [o for o, r in sites.items() if r.get("footprint_class") in ("medium", "large")]
    orgs += [o for o in details if o not in orgs]
    where = news_run.Places(session, geocode)
    now = news_run.utcnow()
    for org in orgs:
        report.companies += 1
        row = {**sites.get(org, {}), **details.get(org, {})}
        if RESIDENTIAL.search(row.get("property_use") or ""):
            report.skipped_residential += 1
            continue
        lat, lon, flags = placement(row, where)
        if lat is None:
            report.skipped_unplaced += 1
            continue
        s = to_signal(row, sites.get(org))
        s.update(lat=lat, lon=lon)
        existing = session.scalar(select(NewsSignal).where(NewsSignal.org_number == s["_org"]))
        if existing is None:
            log = news_run.RunLog()
            existing = news_run.store(session, s, now, log)
            if log.merged:
                report.merged_with_news += 1
            else:
                report.new += 1
                existing.origin = "bolagsverket"
        else:
            report.updated += 1
            existing.what, existing.status, existing.last_seen = s["what"], s["status"], now
            existing.lat, existing.lon, existing.grid_zone = lat, lon, zone_for(lat, lon)
        existing.org_number = s["_org"]
        existing.note = s["_note"] or existing.note
        if existing.origin == "bolagsverket":
            existing.flags = sorted(set(flags))
            existing.score = min(100, ns.score(s) + s["_bonus"])
            existing.level = ns.level(existing.score)
        session.flush()
    session.commit()
    return report


def main() -> None:
    from app.db import Base, SessionLocal, add_missing_columns, engine

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="Rerun the scraper first if Bolagsverket has a new file")
    args = ap.parse_args()
    if args.fetch:
        try:
            print(refresh())
        except Exception as e:  # noqa: BLE001 – still load the last output
            print(f"Problem: scraper rerun failed ({e}); loading the last output")
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        print(load(session).text())


if __name__ == "__main__":
    main()
