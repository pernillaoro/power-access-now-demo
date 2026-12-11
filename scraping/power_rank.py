#!/usr/bin/env python3
"""
Classify cached listings by available power and write CSV files.

The rules live in the backend (backend/app/power/classifier.py); this is a quick
offline view of the same results. To load listings into the database and serve
them through the API, use the backend instead:

    cd backend && python -m app.power.ingest --cache ../scraping/.cache_lokaler

Writes to --out (default power_out/):
    sites.csv               every listing with a power signal, with its category
    ranking.csv             "available_now" listings, highest available kW first
    needs_verification.csv  listings that mention power but not what is free today
    findings.csv            one row per supporting sentence (the evidence)

Usage
    python power_rank.py                                   # reads .cache_lokaler/*.json
    python power_rank.py --input listings.csv --out out/   # CSV with columns url,text (+ optional fields)
    python power_rank.py --all-types                       # include offices/shops, not just industrial

Needs the backend package installed (make install does this).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict
from pathlib import Path

try:
    from app.power.classifier import classify, is_industrial
except ImportError:  # running from a checkout without `pip install -e backend`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from app.power.classifier import classify, is_industrial

def load_listings(args) -> list[dict]:
    rows: list[dict] = []
    if args.input:
        with open(args.input, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                rows.append(r)
        return rows
    cache = Path(args.cache)
    for name in ("lokalguiden.json", "verksamhetslokaler.json"):
        p = cache / name
        if not p.exists():
            continue
        for url, rec in json.loads(p.read_text(encoding="utf-8")).items():
            if rec and rec.get("text"):
                rows.append(rec)
    if not rows:
        sys.exit(f"No listing text found in {cache}/. Run scrape_all.py first, or pass --input.")
    return rows


SITE_FIELDS = [
    "category", "available_kw", "blocks_today", "connection_kw", "fuse_amps",
    "expansion_mentioned", "expansion_mode", "expansion_amount_kw", "expansion_potential_kw",
    "expansion_blocks", "expansion_timing", "expansion_conditions",
    "source", "url", "address", "city", "locale_types", "size_min_m2", "size_max_m2", "lat", "lon",
    "evidence",
]


def site_row(listing: dict, r) -> dict:
    d = {k: v for k, v in asdict(r).items() if k != "findings"}
    d["url"] = listing.get("url", "")
    d["expansion_mentioned"] = "yes" if r.expansion_mentioned else "no"
    for k in ("source", "address", "city", "locale_types", "size_min_m2", "size_max_m2", "lat", "lon"):
        d[k] = listing.get(k)
    return d


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", default=".cache_lokaler", help="Scraper cache folder (default .cache_lokaler)")
    ap.add_argument("--input", help="CSV with at least url,text columns instead of the cache")
    ap.add_argument("--out", default="power_out", help="Output folder (default power_out/)")
    ap.add_argument("--all-types", action="store_true", help="Include non-industrial listings (offices, shops)")
    args = ap.parse_args()

    listings = load_listings(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    sites, findings = [], []
    skipped_type = 0
    for l in listings:
        if not args.all_types and not is_industrial(l.get("locale_types")):
            skipped_type += 1
            continue
        r = classify(l.get("text", ""))
        if r.category is None:
            continue
        sites.append(site_row(l, r))
        for f in r.findings:
            findings.append({"url": l.get("url", ""), **asdict(f)})

    ranking = sorted((s for s in sites if s["category"] == "available_now"), key=lambda s: -s["available_kw"])
    verify = [s for s in sites if s["category"] == "needs_verification"]
    order = {"available_now": 0, "below_threshold": 1, "needs_verification": 2, "excluded": 3}
    sites.sort(key=lambda s: (order[s["category"]], -(s["available_kw"] or 0)))

    write_csv(out / "sites.csv", sites, SITE_FIELDS)
    write_csv(out / "ranking.csv", ranking, SITE_FIELDS)
    write_csv(out / "needs_verification.csv", verify, SITE_FIELDS)
    write_csv(out / "findings.csv", findings, ["url", "kind", "value", "unit", "value_kw", "expansion_mode", "sentence"])

    counts = {c: sum(s["category"] == c for s in sites) for c in order}
    print(f"Read {len(listings)} listings"
          + (f" ({skipped_type} non-industrial skipped)" if skipped_type else "")
          + f"; {len(sites)} with a power signal: "
          + ", ".join(f"{k} {v}" for k, v in counts.items())
          + f"; expansion mentioned in {sum(s['expansion_mentioned'] == 'yes' for s in sites)}.")
    print(f"Wrote {out}/sites.csv, ranking.csv, needs_verification.csv, findings.csv")


if __name__ == "__main__":
    main()
