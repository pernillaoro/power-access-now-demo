"""
Load listings into the database and classify their sites by available power.

    python -m app.power.ingest --cache ../scraping/.cache_lokaler   # scraper page cache
    python -m app.power.ingest --input listings.csv                  # CSV: url,text (+ fields below)
    python -m app.power.ingest --sample                              # the synthetic sample listings
    python -m app.power.ingest --reclassify                          # re-run the rules on stored text

Listing fields (CSV columns / JSON keys / API body): url, text, source, source_id,
address, city, lat, lon, geo_precision, locale_types ("Lager; Verkstad") or
property_types (list), size_min_m2, size_max_m2, deal_type (rent|sale|both|unknown).
Optional curated fields: area_name, published_on (YYYY-MM-DD), landlord, summary, note,
counts_as_available (yes/no: the unit is vacant and its installed connection is usable today).
From the master sheet (app.power.master_sheet): power_flags ("transformer,HV"), sheet_kw,
sheet_stated. The sheet's figure is used only when the text gives none; see recompute_site_power.
text_is_excerpt (yes): the text is a short excerpt, so it never replaces a listing's stored text.

Listings with the same city and street address (with house number) are one site.
A listing is only re-processed when its text or the classifier version changes.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.db import Base, SessionLocal, add_missing_columns, engine
from app.models import Listing, PowerFinding, Site, SitePower
from app.power.classifier import BLOCK_KW, EXTRACTOR_VERSION, Finding, SiteResult, amps_to_kw, extract_findings, is_industrial, summarize
from app.power.todo import compute_todo

SAMPLE_SOURCE = "synthetic-sample"
# Real listing files in data/ that `python -m app.seed` loads (again) on every start.
# Loading is idempotent: unchanged listings are skipped.
LISTING_FILES = ("lokalguiden_high_power_en.csv", "objektvision_high_power_en.csv", "master_listings.csv")
SOURCE_DEAL_TYPE = {"lokalguiden": "rent", "verksamhetslokaler": "rent"}


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def fold(s: str | None) -> str:
    """'Göteborg ' -> 'goteborg'; accents, case and punctuation removed."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def match_key(data: dict) -> str:
    address = data.get("address") or ""
    if data.get("city") and re.search(r"\d", address):
        return f"{fold(data['city'])}|{fold(address)}"
    return f"url|{data['url']}"  # no usable address: the listing is its own site


def _types(data: dict) -> list[str]:
    if isinstance(data.get("property_types"), list):
        return [t for t in data["property_types"] if t]
    return [t.strip() for t in (data.get("locale_types") or "").split(";") if t.strip()]


def _num(v) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@dataclass
class IngestStats:
    new: int = 0
    updated: int = 0
    unchanged: int = 0

    def __str__(self) -> str:
        return f"{self.new} new, {self.updated} updated, {self.unchanged} unchanged"


def _update_site(site: Site, data: dict) -> None:
    site.address = site.address or data.get("address")
    site.city = site.city or data.get("city")
    lat, lon = _num(data.get("lat")), _num(data.get("lon"))
    if lat is not None and lon is not None and (site.lat is None or (site.geo_precision and not data.get("geo_precision"))):
        site.lat, site.lon, site.geo_precision = lat, lon, data.get("geo_precision") or None
    types = list(dict.fromkeys((site.property_types or []) + _types(data)))
    site.property_types = types
    site.is_industrial = is_industrial("; ".join(types))
    deal = data.get("deal_type") or SOURCE_DEAL_TYPE.get(data.get("source") or "", "unknown")
    if site.deal_type in (None, "unknown"):
        site.deal_type = deal
    elif deal not in ("unknown", site.deal_type):
        site.deal_type = "both"
    if data.get("area_name"):
        site.area_name = data["area_name"]
    lo, hi = _num(data.get("size_min_m2")), _num(data.get("size_max_m2"))
    if lo is not None:
        site.size_min_m2 = lo if site.size_min_m2 is None else min(site.size_min_m2, lo)
    if hi is not None:
        site.size_max_m2 = hi if site.size_max_m2 is None else max(site.size_max_m2, hi)


def ingest_listing(session: Session, data: dict, stats: IngestStats | None = None) -> Site:
    """Store one listing (insert or update), then reclassify its site."""
    stats = stats or IngestStats()
    text = data.get("text") or ""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    t = now()

    listing = session.scalar(select(Listing).where(Listing.url == data["url"]))
    # An excerpt of a listing whose full page text we stored from elsewhere (e.g. a scraper).
    excerpt_of_known = (listing is not None and bool(listing.full_text) and listing.full_text != text
                        and _bool(data.get("text_is_excerpt")))
    if excerpt_of_known:  # keep the full page text we already have
        text, digest = listing.full_text, listing.text_hash
    # An excerpt also keeps the listing on its site, unless that site has no address yet and
    # the excerpt brings one (e.g. a corrected row in data/master_overrides.csv).
    if excerpt_of_known and not (listing.site.match_key.startswith("url|") and not match_key(data).startswith("url|")):
        site = listing.site
    else:
        site = session.scalar(select(Site).where(Site.match_key == match_key(data)))
    if site is None:
        key = match_key(data)
        site = Site(match_key=key, property_types=[])
        session.add(site)
    _update_site(site, data)

    if listing is None:
        listing = Listing(url=data["url"], first_seen=t, full_text="", text_hash="")
        session.add(listing)
        stats.new += 1
    elif listing.text_hash == digest and _version(listing) == EXTRACTOR_VERSION and listing.site is site:
        listing.last_seen = t
        if _update_curated(listing, data):
            recompute_site_power(session, site)
        stats.unchanged += 1
        return site
    else:
        stats.updated += 1

    old_site = listing.site if listing.site_id else None
    listing.site = site
    listing.source = data.get("source") or "manual"
    listing.source_id = str(data["source_id"]) if data.get("source_id") not in (None, "") else None
    listing.full_text = text
    listing.text_hash = digest
    listing.last_seen = t
    _update_curated(listing, data)
    _store_findings(listing, extract_findings(text))
    session.flush()

    recompute_site_power(session, site)
    if old_site is not None and old_site is not site:
        recompute_site_power(session, old_site)
    return site


def _date(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _bool(v) -> bool | None:
    if isinstance(v, bool) or v is None:
        return v
    t = str(v).strip().lower()
    return True if t in ("yes", "true", "1", "ja") else False if t in ("no", "false", "0", "nej") else None


def _update_curated(listing: Listing, data: dict) -> bool:
    """Store curated metadata. Returns True when the site must be reclassified."""
    for attr in ("landlord", "summary", "note"):
        if data.get(attr):
            setattr(listing, attr, data[attr])
    if data.get("published_on"):
        listing.published_on = _date(data["published_on"])
    changed = False
    flag = _bool(data.get("counts_as_available"))
    if flag is not None and flag != listing.counts_as_available:  # absent or blank: keep the earlier mark
        listing.counts_as_available = flag
        changed = True
    if data.get("power_flags") or _num(data.get("sheet_kw")) is not None:  # blank: keep what's stored
        flags = data.get("power_flags") or []
        if isinstance(flags, str):
            flags = [f.strip() for f in flags.split(",") if f.strip()]
        sheet = (flags or None, _num(data.get("sheet_kw")), data.get("sheet_stated") or None)
        if sheet != (listing.power_flags, listing.sheet_kw, listing.sheet_stated):
            listing.power_flags, listing.sheet_kw, listing.sheet_stated = sheet
            changed = True
    return changed


def _version(listing: Listing) -> str | None:
    return listing.findings[0].extractor_version if listing.findings else EXTRACTOR_VERSION


def _store_findings(listing: Listing, findings: list[Finding]) -> None:
    listing.findings.clear()
    for f in findings:
        listing.findings.append(
            PowerFinding(
                kind=f.kind, value=f.value, unit=f.unit, value_kw=f.value_kw,
                expansion_mode=f.expansion_mode, sentence=f.sentence, extractor_version=EXTRACTOR_VERSION,
            )
        )


def recompute_site_power(session: Session, site: Site) -> SitePower | None:
    """Classify a site from the findings of all its listings. Keeps manual verification."""
    session.flush()
    findings = [
        Finding(kind=p.kind, sentence=p.sentence, value=p.value, unit=p.unit,
                value_kw=p.value_kw, expansion_mode=p.expansion_mode)
        for listing in site.listings
        for p in listing.findings
    ]
    r = summarize(findings)
    sheet_note = _apply_sheet(site, r)
    power = site.power
    if r.category is None:
        if power is not None and power.verified_kw is None:
            session.delete(power)
            site.power = None
        _set_todo(site, r, None, sheet_note)
        return None
    if power is None:
        power = SitePower(site=site)
        session.add(power)
    _apply_curated_availability(site, r)
    power.category = r.category
    power.available_kw = r.available_kw
    power.available_basis = r.available_basis
    power.blocks_today = r.blocks_today
    power.connection_kw = r.connection_kw
    power.fuse_amps = r.fuse_amps
    power.expansion_mentioned = r.expansion_mentioned
    power.expansion_mode = r.expansion_mode
    power.expansion_amount_kw = r.expansion_amount_kw
    power.expansion_potential_kw = r.expansion_potential_kw
    power.expansion_blocks = r.expansion_blocks
    power.expansion_timing = r.expansion_timing
    power.expansion_conditions = r.expansion_conditions
    power.evidence_sentence = r.evidence
    power.classified_at = now()
    power.extractor_version = EXTRACTOR_VERSION
    _set_todo(site, r, power.verified_kw, sheet_note)
    return power


def _set_todo(site: Site, r: SiteResult, verified_kw: float | None, sheet_note: str | None) -> None:
    site.todo, site.missing, site.todo_note = compute_todo(site, r, verified_kw, sheet_note)


def _apply_sheet(site: Site, r: SiteResult) -> str | None:
    """Fill gaps from the master sheet when the listing text gives no figure.

    The text is the evidence, so it wins. Only when it yields no size at all (no free kW,
    connection, fuse or expansion figure) is the sheet's figure used, as a connection or
    fuse: free capacity is still unknown. Power flags without any figure ("transformer",
    "HV", "datacenter") make the site worth verifying. Returns a note for the work list."""
    sheet = [l for l in site.listings if l.sheet_kw]
    has_size = any(v is not None for v in (r.available_kw, r.connection_kw, r.fuse_amps, r.expansion_amount_kw))
    if sheet and not has_size:
        best = max(sheet, key=lambda l: l.sheet_kw)
        stated = best.sheet_stated or f"{best.sheet_kw:g} kW"
        amps = re.fullmatch(r"\s*([\d\s.,]+)\s*A\s*", stated)
        if amps:
            r.fuse_amps = int(float(re.sub(r"[\s,]", "", amps.group(1))))
        else:
            r.connection_kw = best.sheet_kw
        r.category = "needs_verification"
        r.evidence = best.full_text or f"Sheet: {stated}"
        return f"Figure from the team's sheet ({stated}); the listing excerpt doesn't state it in a form we read"
    flags = sorted({f for l in site.listings for f in (l.power_flags or []) if "no figure" not in f})
    vague = any("no figure" in f for l in site.listings for f in (l.power_flags or []))
    if (flags or vague) and r.category in (None, "excluded"):
        r.category = "needs_verification"
        r.evidence = r.evidence or next((l.full_text for l in site.listings if l.full_text), None)
        what = ", ".join(flags) if flags else "power"
        return f"Listing mentions {what} without a figure"
    return None


def _apply_curated_availability(site: Site, r: SiteResult) -> None:
    """A curator marked a listing as a vacant unit whose installed connection the tenant
    gets: count that connection (or the fuse, converted to kW) as available today."""
    r.available_basis = "listing" if r.available_kw is not None else None
    if r.category != "needs_verification" or not any(l.counts_as_available for l in site.listings):
        return
    if r.connection_kw is not None:
        kw, basis = r.connection_kw, "installed_connection"
    elif r.fuse_amps is not None:
        kw, basis = float(round(amps_to_kw(r.fuse_amps))), "fuse_at_400v"  # whole kW, as in the rule's table
    else:
        return  # no size: stays "needs verification"
    r.available_kw, r.available_basis = kw, basis
    r.blocks_today = int(kw // BLOCK_KW)
    r.category = "available_now" if r.blocks_today >= 1 else "below_threshold"
    if r.expansion_mode == "by" and r.expansion_amount_kw is not None:
        r.expansion_potential_kw = kw + r.expansion_amount_kw
        r.expansion_blocks = int(r.expansion_potential_kw // BLOCK_KW)


def remove_listings(session: Session, urls: set[str]) -> int:
    """Delete listings (e.g. found to be outside Sweden), reclassify their sites, and drop
    sites left with no listings at all."""
    n = 0
    for listing in session.scalars(select(Listing).where(Listing.url.in_(urls))).all():
        site = listing.site
        session.delete(listing)
        session.flush()
        session.refresh(site)
        recompute_site_power(session, site)
        n += 1
    for site in session.scalars(select(Site).where(~Site.listings.any())).all():
        session.delete(site)
    session.commit()
    return n


def refresh_todo(session: Session) -> int:
    """Work out the data work for sites stored before app.power.todo existed."""
    sites = session.scalars(select(Site).where(Site.todo.is_(None))).all()
    for site in sites:
        recompute_site_power(session, site)
    session.commit()
    return len(sites)


def ingest_many(session: Session, rows: list[dict]) -> IngestStats:
    stats = IngestStats()
    for row in rows:
        if row.get("url") and row.get("text") is not None:
            ingest_listing(session, row, stats)
    session.commit()
    return stats


def reclassify_all(session: Session) -> int:
    """Re-run the classifier on every stored listing (after the rules change)."""
    n = 0
    for listing in session.scalars(select(Listing)):
        _store_findings(listing, extract_findings(listing.full_text))
        n += 1
    session.flush()
    for site in session.scalars(select(Site)):
        recompute_site_power(session, site)
    session.commit()
    return n


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------
def read_cache(folder: Path) -> list[dict]:
    rows = []
    for name in ("lokalguiden.json", "verksamhetslokaler.json"):
        p = folder / name
        if p.exists():
            rows += [r for r in json.loads(p.read_text(encoding="utf-8")).values() if r and r.get("url")]
    return rows


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def load_sample_listings(session: Session) -> IngestStats:
    return ingest_many(session, read_csv(config.DATA_DIR / "sample_listings.csv"))


def load_listing_files(session: Session) -> IngestStats:
    stats = IngestStats()
    for name in LISTING_FILES:
        path = config.DATA_DIR / name
        if path.exists():
            s = ingest_many(session, read_csv(path))
            stats.new, stats.updated, stats.unchanged = stats.new + s.new, stats.updated + s.updated, stats.unchanged + s.unchanged
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--cache", type=Path, help="Scraper page cache folder (e.g. ../scraping/.cache_lokaler)")
    src.add_argument("--input", type=Path, help="CSV file with url,text and optional site fields")
    src.add_argument("--sample", action="store_true", help="Load data/sample_listings.csv (synthetic)")
    src.add_argument("--reclassify", action="store_true", help="Re-run the rules on all stored listings")
    args = ap.parse_args()

    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        if args.reclassify:
            print(f"Reclassified {reclassify_all(session)} listings")
            return
        if args.sample:
            stats = load_sample_listings(session)
        else:
            rows = read_cache(args.cache) if args.cache else read_csv(args.input)
            stats = ingest_many(session, rows)
        counts = {}
        for (cat,) in session.execute(select(SitePower.category)):
            counts[cat] = counts.get(cat, 0) + 1
    print(f"Listings: {stats}. Sites by category: {counts or 'none'}")


if __name__ == "__main__":
    main()
