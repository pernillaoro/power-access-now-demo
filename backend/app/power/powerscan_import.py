"""Load the latest powerscan run (../powerscan, the daily listing scan) into the database.

    python -m app.power.powerscan_import                    # powerscan/output + powerscan/state
    python -m app.power.powerscan_import --dir /srv/powerscan --no-geocode

powerscan writes output/master_latest.csv with the same columns as the team's master
sheet (that sheet came from powerscan), so the rows go through the same normaliser as
the sheet (app.power.master_sheet: corrections, towns, joining curated sites). Two
differences: the listing text is the full description from powerscan's state file
(state/seen.json) instead of the 250-character excerpt, and new rows with a power figure
or flag are geocoded (Nominatim, cached in the state folder so daily runs stay cheap).

Then every site is reclassified, given its grid zone, and its data to-do list refreshed.
Runs daily after powerscan (deploy/daily.sh).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app import config
from app.power import master_sheet
from app.power.ingest import ingest_many, refresh_todo, remove_listings

POWERSCAN_DIR = Path(os.getenv("POWERSCAN_DIR", config.DATA_DIR.parent / "powerscan"))


@dataclass
class ImportReport:
    rows: int = 0
    full_text: int = 0
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    zoned: int = 0
    normalise: dict = field(default_factory=dict)
    geocode: dict = field(default_factory=dict)

    def text(self) -> str:
        return (f"powerscan rows: {self.rows} (full text for {self.full_text}) · listings new {self.new}, "
                f"updated {self.updated}, unchanged {self.unchanged} · sites with a grid zone: {self.zoned}\n"
                f"normalise: {json.dumps(self.normalise)}" + (f"\ngeocode: {json.dumps(self.geocode)}" if self.geocode else ""))


def read_latest(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [r for r in csv.DictReader(fh) if any((v or "").strip() for v in r.values())]


def full_texts(state_path: Path) -> dict[str, str]:
    """url -> full listing text, for listings powerscan still sees (not removed)."""
    if not state_path.exists():
        return {}
    state = json.loads(state_path.read_text(encoding="utf-8"))
    out = {}
    for entry in state.values():
        record = entry.get("record") or {}
        if not entry.get("removed") and record.get("url") and (record.get("text") or "").strip():
            out[record["url"]] = record["text"].strip()
    return out


def geocode_cache(state_dir: Path) -> Path:
    """The cache lives with powerscan's state (a volume on the server); first seeded from
    the repo's cache so the thousands of lookups already done aren't repeated."""
    path = state_dir / master_sheet.GEOCODE_CACHE
    seed = config.DATA_DIR / master_sheet.GEOCODE_CACHE
    if not path.exists() and seed.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seed, path)
    return path


def load(session: Session, ps_dir: Path = POWERSCAN_DIR, geocode: bool = True) -> ImportReport:
    from app.carbon.run import assign_zones

    report = ImportReport()
    latest = ps_dir / "output" / "master_latest.csv"
    if not latest.exists():
        raise FileNotFoundError(f"{latest} not found: run powerscan first (cd powerscan && python -m src.run)")
    sheet_rows = read_latest(latest)
    report.rows = len(sheet_rows)
    rows, report.normalise = master_sheet.normalise(sheet_rows)
    texts = full_texts(ps_dir / "state" / "seen.json")
    for r in rows:
        text = texts.get(r["url"])
        if text:
            r["text"], r["text_is_excerpt"] = text, "no"
            report.full_text += 1
    if geocode:
        report.geocode = master_sheet.geocode(rows, geocode_cache(ps_dir / "state"))
    for r in rows:
        r.pop("_joined", None)
    stats = ingest_many(session, rows)
    report.new, report.updated, report.unchanged = stats.new, stats.updated, stats.unchanged
    remove_listings(session, master_sheet.excluded_urls())
    report.zoned = assign_zones(session).zoned
    refresh_todo(session)
    session.commit()
    return report


def main() -> None:
    from app.db import Base, SessionLocal, add_missing_columns, engine

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=POWERSCAN_DIR, help="powerscan folder (output/ and state/)")
    ap.add_argument("--no-geocode", action="store_true", help="Don't look up coordinates for new rows")
    args = ap.parse_args()
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        print(load(session, args.dir, geocode=not args.no_geocode).text())


if __name__ == "__main__":
    main()
