#!/usr/bin/env python3
"""
acquirable_property.py - which bankrupt / liquidated companies had physical
property (real estate, or fitted-out premises and machinery) that the estate
is now likely to sell or vacate.

Pipeline
    1. Read site_footprint.py output (--sites) and the konkurs_watch events it
       was built from (--events, derived from the sites file name by default).
    2. Keep companies whose procedure is still ongoing. A bankruptcy trustee
       (konkursförvaltare) or liquidator sells the assets; once the procedure
       has ended the property is normally already sold.
    3. Grade the evidence of physical property (see grade_property):
         1 owned          annual report books buildings/land (ByggnaderMark)
         2 likely owned   real-estate company (SNI 68.1/68.2) with tangible assets
         3 possibly owned real-estate SNI or a property-company name (e.g. "... Fastighets AB",
                          "Aktiebolaget Bjurliden 1"), but no digital annual report to check it
                          against
         4 premises       rented premises with fit-out or machinery, likely vacated
                          (not for sale, but the connection may be taken over)
    4. Locate the property (asset_location.py): an asset address or property
       designation from the annual report or company name; when none is found, the
       company's address. Then Nominatim and the Vattenfall capacity map (cached in
       the same lookup db). location_type says which one was used.
    5. Add a property-designation hint, a trustee/liquidator contact hint
       (the c/o address a bankrupt company is moved to), and a next step.

Usage
    python acquirable_property.py --sites out/sites_2026-11-30.jsonl
    python acquirable_property.py --sites ... --owned-only        # tiers 1-3 only
    python acquirable_property.py --sites ... --no-geocode        # no network lookups

Outputs (in --out-dir)
    acquirable_<date>.csv / .jsonl   one row per company, best evidence first, in EnergyAds'
                                     listing scheme (columns of its data/lokalguiden_high_power_en.csv)
                                     with the website link 'url' replaced by 'contact'
    acquirable_<date>_details.jsonl  the same companies with every field (tier, reasons, grid, ...)

Known limits - read these
    * Book value (ByggnaderMark) is the value in the latest digital annual report,
      not a market value, and the property may have been sold since. See
      report_age_years.
    * Property held as investment property under K3 may not be tagged ByggnaderMark;
      such companies land in tier 2 via tangible assets, or are missed.
    * When location_type is 'company address', no asset address was found. For
      real-estate companies that is often the owner's office, not the property.
      Check the property register (Lantmäteriet) for property owned by the
      organisation number.
    * The contact hint is the c/o address in Bolagsverket's register. It is often,
      but not always, the trustee's law firm. Post- och Inrikes Tidningar names
      the trustee for certain.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from asset_location import locate_asset, report_text
from site_footprint import Cache, Geocoder, grid_lookup, load_scb, open_index

GRID_FIELDS = ("grid_owner", "substation", "spare_mw_high_consumption", "spare_mw_text", "years_to_connection",
               "grid_note")

OWNED_MIN_TANGIBLE_SEK = 500_000   # tier 2: real-estate company with at least this in tangible assets
PREMISES_MIN_SEK = 500_000         # tier 4: fit-out of rented premises or machinery of at least this

TIER_LABELS = {1: "owned", 2: "likely owned", 3: "possibly owned", 4: "premises/equipment"}

# SNI 2007, 68.1 trading own real estate, 68.2 renting/operating own or leased real estate.
# 68.3 (agents, managers on a fee basis) does not own the property.
SNI_PROPERTY_USE = {
    "68100": "trading own real estate",
    "68201": "residential",
    "68202": "industrial premises",
    "68203": "commercial premises",
    "68204": "residential (housing co-op)",
    "68209": "other real estate",
}
OWN_RE = re.compile(
    r"\b(äga|äger|förvärva|köpa|förvalta)\b[^.]{0,60}?\b(fast\s+egendom|fastighet(?!s(?:service|skötsel|underhåll|"
    r"förmedling|branschen|området|utveckling|vård))\w*)",
    re.IGNORECASE,
)
# 'Gislaved Bobus 1:23' in a text, or a company named after its property, e.g. 'Aktiebolaget Bjurliden 1'
DESIGNATION_TEXT_RE = re.compile(r"\b([A-ZÅÄÖ][a-zåäöé-]+(?:\s+[A-ZÅÄÖ]?[a-zåäöé-]+)?\s+\d+:\d+)\b")
PROPERTY_NAME_RE = re.compile(r"fastighet(?!s(?:service|skötsel|underhåll|förmedling|direktör|städ|vård|teknik|mäkl|el\b))\w*"
                              r"|real estate|property",
                              re.IGNORECASE)
TRUSTEE_RE = re.compile(r"advokat|law\b|juridik|konkursförvalt", re.IGNORECASE)
RESIDENTIAL_SNI = {"68201", "68204"}
DESIGNATION_NAME_RE = re.compile(
    r"^(?:Aktiebolaget|Fastighets(?:aktiebolaget|bolaget|\s*AB)|Bostadsrättsföreningen|AB)\s+([A-ZÅÄÖ][\wåäöÅÄÖ-]+\s+\d+)\s*(?:AB)?$"
)

FIELDS = [
    "org_number", "org_number_formatted", "name",
    "property_tier", "property_evidence", "evidence_reasons", "property_use", "property_designation_hint",
    "acquirable_via", "event_type", "event_date", "days_since_event",
    "buildings_land_sek", "tangible_assets_sek", "machinery_sek", "leasehold_improvements_sek",
    "report_period_end", "report_age_years", "sni_code", "employees",
    "contact_hint", "next_step",
    "location_type", "address", "postal_code", "city", "address_source", "asset_evidence",
    "lat", "lon", "geo_precision", "property_types",
    "grid_owner", "substation", "spare_mw_high_consumption", "spare_mw_text", "years_to_connection", "grid_note",
    "business_description",
]


def load_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


# sites files written before site_footprint.py switched to EnergyAds' notation
OLD_SITE_FIELDS = {"site_street": "address", "site_postal_code": "postal_code", "site_city": "city",
                   "site_source": "address_source", "geocode_match": "geo_precision"}
OLD_PRECISION = {"street": "address", "postcode": "area", "town": "area"}


def normalize_site(s: dict) -> dict:
    if "site_street" not in s:
        return s
    s = {OLD_SITE_FIELDS.get(k, k): v for k, v in s.items() if k != "site_precision"}
    s["geo_precision"] = OLD_PRECISION.get(s.get("geo_precision"), s.get("geo_precision"))
    if s.get("address"):
        s["address"] = s["address"].title()
    if s.get("city"):
        s["city"] = s["city"].title()
    return s


def pick_events(events: list[dict]) -> dict[str, dict]:
    """One event per company, bankruptcy before liquidation (same rule as site_footprint.py)."""
    out: dict[str, dict] = {}
    for e in events:
        prev = out.get(e["org_number"])
        if prev is None or (e["event_type"].startswith("BANKRUPTCY") and not prev["event_type"].startswith("BANKRUPTCY")):
            out[e["org_number"]] = e
    return out


def grade_property(r: dict) -> tuple[int | None, list[str]]:
    """Return (tier, reasons). tier None means no evidence of physical property."""
    sni = r.get("sni_code") or ""
    owns_sni = sni[:3] in ("681", "682")
    has_report = bool(r.get("report_period_end"))
    buildings = r.get("buildings_land_sek") or 0
    tangible = r.get("tangible_assets_sek") or 0
    text = " ".join(filter(None, [r.get("business_description"), r.get("business_text")]))
    own_text = OWN_RE.search(text)

    if buildings > 0:
        return 1, [f"annual report {r['report_period_end']}: buildings/land {buildings / 1e6:.2f} MSEK"]
    if owns_sni and tangible >= OWNED_MIN_TANGIBLE_SEK:
        return 2, [f"real-estate company (SNI {sni})",
                   f"annual report {r['report_period_end']}: tangible assets {tangible / 1e6:.2f} MSEK"]
    # Articles of association alone are too weak ("äga och förvalta värdepapper och fast egendom" is
    # boilerplate), so tier 3 needs a real-estate SNI code or a property-company name as well.
    property_name = PROPERTY_NAME_RE.search(r.get("name") or "") or DESIGNATION_NAME_RE.match(r.get("name") or "")
    if (owns_sni or property_name) and not has_report:
        why = [f"real-estate company (SNI {sni})"] if owns_sni else [f"name: '{property_name.group(0)}'"]
        if own_text:
            why.append(f"articles: '{own_text.group(0)}'")
        return 3, why + ["no digital annual report to confirm"]
    leasehold = r.get("leasehold_improvements_sek") or 0
    machinery = r.get("machinery_sek") or 0
    why = []
    if leasehold >= PREMISES_MIN_SEK:
        why.append(f"fit-out of rented premises {leasehold / 1e6:.2f} MSEK")
    if machinery >= PREMISES_MIN_SEK:
        why.append(f"machinery {machinery / 1e6:.2f} MSEK")
    if r.get("sni_group") and r.get("footprint_class") in ("medium", "large"):
        why.append(f"space-intensive industry ({r['sni_group']}), footprint {r['footprint_class']}")
    return (4, why) if why else (None, [])


def designation_hint(r: dict) -> str | None:
    m = DESIGNATION_NAME_RE.match(r.get("name") or "")
    if m:
        return f"{m.group(1)} (from company name)"
    for field in ("business_text", "business_description"):
        m = DESIGNATION_TEXT_RE.search(r.get(field) or "")
        if m:
            return m.group(1)
    return None


def contact_hint(address_raw: str | None) -> str | None:
    """The c/o part of the registered address when it is a law firm (often the trustee).

    Shelf-company providers such as Svenska Standardbolag also appear as c/o but are not trustees.
    """
    if not address_raw or address_raw.count("$") < 3:
        return None
    street, co, city = (address_raw.split("$") + [""] * 3)[:3]
    if co.strip() and TRUSTEE_RE.search(co):
        return f"{co.strip()}, {street.strip()}, {city.strip().title()}"
    return None


def next_step(r: dict) -> str:
    who = "the bankruptcy trustee" if r["event_type"].startswith("BANKRUPTCY") else "the liquidator"
    if r.get("contact_hint"):
        who += f" (likely {r['contact_hint'].split(',')[0]})"
    what = r.get("property_designation_hint") or "the property"
    if r["property_tier"] == 4:
        return (f"Ask {who} who the landlord is and when the premises are vacated, and the size of the "
                f"grid subscription in amperes.")
    step = f"Ask {who} whether {what} is for sale and the size of its grid subscription in amperes."
    if r["property_tier"] >= 2:
        step = f"Check Lantmäteriet's property register for property owned by {r['org_number_formatted']}. " + step
    return step


# EnergyAds listing columns, in the order of its data/lokalguiden_high_power_en.csv, with the
# website link ('url') replaced by contact information ('contact').
ENERGYADS_FIELDS = [
    "no", "address", "city", "area_name", "lat", "lon", "geo_precision", "size_min_m2", "size_max_m2",
    "locale_types", "summary", "summary_sv", "amps_approx", "published_on", "landlord", "note",
    "counts_as_available", "deal_type", "source", "source_id", "contact", "text",
]
ENERGYADS_SOURCE = "bolagsverket-konkurs"
# Real-estate SNI codes -> EnergyAds property type names (other industries come from site_footprint.py)
SNI_LOCALE_TYPES = {"68100": "Other premises", "68201": "Residential", "68202": "Industrial premises",
                    "68203": "Commercial premises", "68204": "Residential", "68209": "Other premises"}
EVIDENCE_SV = {1: "ägd fastighet", 2: "troligen ägd fastighet", 3: "möjligen ägd fastighet",
               4: "lokaler/utrustning"}


# Firms that act as bankruptcy trustees without "advokat" in the name
TRUSTEE_FIRM_RE = re.compile(r"ackordscentralen|konkursbyrå", re.IGNORECASE)


def upper1(s: str) -> str:
    return s[:1].upper() + s[1:]


def fmt_postal(p: str) -> str:
    p = re.sub(r"\D", "", p or "")
    return f"{p[:3]} {p[3:]}" if len(p) == 5 else p


def contact_info(r: dict) -> str:
    """Who to contact about the property, with postal address. Open data has no phone or e-mail.

    Bankrupt companies are usually moved to c/o the trustee's (or liquidator's) law firm, so a
    law-firm c/o address is given as the likely trustee; otherwise the company's registered address.
    """
    raw = r.get("address_raw") or ""
    street, co, city, postal = ((raw.split("$") + [""] * 4)[:4]) if raw.count("$") >= 3 else ("", "", "", "")
    street, city = street.strip().title(), city.strip().title()
    co = re.sub(r"^c/?o\s+", "c/o ", co.strip(), flags=re.IGNORECASE)  # 'Co Michael ...' -> 'c/o Michael ...'
    where = ", ".join(x for x in (street, f"{fmt_postal(postal)} {city}".strip()) if x)
    role = "trustee (konkursförvaltare)" if r["event_type"].startswith("BANKRUPTCY") else "liquidator (likvidator)"
    estate = f"{r['name']} ({r['org_number_formatted']})"
    if co and (TRUSTEE_RE.search(co) or TRUSTEE_FIRM_RE.search(co)):
        firm = co[4:] if co.startswith("c/o ") else co
        whose = "Estate of" if r["event_type"].startswith("BANKRUPTCY") else "For"
        return f"Likely {role}: {firm}, {where}. {whose} {estate}"
    if where:
        return f"Company, registered address: {estate}, {f'{co}, ' if co else ''}{where}"
    return f"Company: {estate}, no address on record"


def grid_text(r: dict, sv: bool = False) -> str:
    if r.get("spare_mw_text"):
        if sv:
            return (f"Vattenfall {r['substation']}: {r['spare_mw_text']} MW ledigt för hög elkonsumtion, "
                    f"{r['years_to_connection']} år till anslutning")
        return (f"Vattenfall {r['substation']}: {r['spare_mw_text']} MW spare for high consumption, "
                f"{r['years_to_connection']} years to connection")
    owner = r.get("grid_owner")
    if not owner:
        return "nätägare okänd" if sv else "grid owner unknown"
    return f"nätägare {owner}" if sv else f"grid owner {owner}"


def energyads_row(no: int, r: dict) -> dict:
    tier, bankrupt = r["property_tier"], r["event_type"].startswith("BANKRUPTCY")
    value = r.get("buildings_land_sek") or r.get("tangible_assets_sek")
    what = f"buildings/land {r['buildings_land_sek'] / 1e6:.2f} MSEK" if r.get("buildings_land_sek") else \
        f"tangible assets {value / 1e6:.2f} MSEK" if value else ""
    what_sv = what.replace("buildings/land", "byggnader/mark").replace("tangible assets", "materiella tillgångar") \
        .replace(".", ",")
    event = ("Bankruptcy" if bankrupt else "Liquidation") + f" {r['event_date']}"
    event_sv = ("Konkurs" if bankrupt else "Likvidation") + f" {r['event_date']}"
    summary = f"{event}. {upper1(r['property_evidence'])} property" + (f": {what}" if what else "") + \
        f". {upper1(grid_text(r))}."
    summary_sv = f"{event_sv}. {upper1(EVIDENCE_SV[tier])}" + (f": {what_sv}" if what_sv else "") + \
        f". {upper1(grid_text(r, sv=True))}."
    note = (f"{upper1(TIER_LABELS[tier])} – " + "; ".join(r.get("evidence_reasons") or [])
            + f". Location: {r.get('location_type')}, {r.get('address_source')}. Next step: {r.get('next_step')}")
    types = r.get("property_types") or ([SNI_LOCALE_TYPES[r["sni_code"]]] if r.get("sni_code") in SNI_LOCALE_TYPES else [])
    return {
        "no": no,
        "address": r.get("address") or "",
        "city": r.get("city") or "",
        "area_name": r.get("city") or "",
        "lat": r.get("lat"),
        "lon": r.get("lon"),
        "geo_precision": r.get("geo_precision") or "",
        "size_min_m2": "",
        "size_max_m2": "",
        "locale_types": "; ".join(types),
        "summary": summary,
        "summary_sv": summary_sv,
        "amps_approx": "",
        "published_on": r.get("event_date") or "",
        "landlord": f"{r['name']} ({'bankruptcy estate' if bankrupt else 'in liquidation'})" if tier <= 3 else "",
        "note": note,
        "counts_as_available": "",  # unknown: whether the connection is usable today must be asked
        "deal_type": "rent" if tier == 4 else "sale",
        "source": ENERGYADS_SOURCE,
        "source_id": r["org_number"],
        "contact": contact_info(r),
        "text": r.get("business_text") or r.get("business_description") or "",
    }


def write_outputs(rows: list[dict], out_dir: Path, stem: str) -> tuple[Path, Path, Path]:
    """<stem>.csv/.jsonl in EnergyAds' listing scheme; <stem>_details.jsonl with every field."""
    out_dir.mkdir(parents=True, exist_ok=True)
    jp, cp, dp = out_dir / f"{stem}.jsonl", out_dir / f"{stem}.csv", out_dir / f"{stem}_details.jsonl"
    listings = [energyads_row(i, r) for i, r in enumerate(rows, 1)]
    with open(jp, "w", encoding="utf-8") as fh:
        for row in listings:
            fh.write(json.dumps({k: (None if row[k] == "" else row[k]) for k in ENERGYADS_FIELDS},
                                ensure_ascii=False) + "\n")
    with open(cp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=ENERGYADS_FIELDS)
        w.writeheader()
        for row in listings:
            w.writerow({k: "" if row[k] is None else row[k] for k in ENERGYADS_FIELDS})
    with open(dp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps({k: r.get(k) for k in FIELDS}, ensure_ascii=False) + "\n")
    return jp, cp, dp


def main() -> int:
    ap = argparse.ArgumentParser(description="Find bankrupt/liquidated companies with property the estate can sell.")
    ap.add_argument("--sites", type=Path, required=True, help="sites_<date>.jsonl from site_footprint.py")
    ap.add_argument("--events", type=Path, default=None,
                    help="konkurs_events_<date>.jsonl (default: next to --sites, same date)")
    ap.add_argument("--scb-file", type=Path, default=Path("data/scb_bulkfil.zip"))
    ap.add_argument("--cache-db", type=Path, default=Path("data/lookup_cache.db"))
    ap.add_argument("--index-db", type=Path, default=Path("data/arsred_index.db"),
                    help="annual report index from site_footprint.py, used to read reports for asset addresses")
    ap.add_argument("--as-of", default=None, help="date (YYYY-MM-DD) for days_since_event, default today")
    ap.add_argument("--owned-only", action="store_true", help="only tiers 1-3 (owned real estate)")
    ap.add_argument("--skip-residential", action="store_true",
                    help="drop residential real estate (SNI 68201/68204, e.g. housing co-ops)")
    ap.add_argument("--no-geocode", action="store_true", help="skip locating companies site_footprint.py did not locate")
    ap.add_argument("--out-dir", type=Path, default=Path("out"))
    args = ap.parse_args()

    stem_date = args.sites.stem.replace("sites_", "")
    events_path = args.events or args.sites.with_name(f"konkurs_events_{stem_date}.jsonl")
    if not events_path.exists():
        raise SystemExit(f"Events file not found: {events_path} (pass --events)")
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()

    sites = [normalize_site(s) for s in load_jsonl(args.sites)]
    events = pick_events(load_jsonl(events_path))
    print(f"{len(sites)} companies in {args.sites.name}", file=sys.stderr)

    rows, skipped = [], Counter()
    for s in sites:
        e = events.get(s["org_number"], {})
        if e.get("procedure_status") not in (None, "ongoing"):
            skipped["procedure ended"] += 1
            continue
        r = {**s, "business_description": e.get("business_description"), "address_raw": e.get("address_raw")}
        tier, reasons = grade_property(r)
        if tier is None or (args.owned_only and tier == 4):
            skipped["no property evidence" if tier is None else "premises only (--owned-only)"] += 1
            continue
        if args.skip_residential and r.get("sni_code") in RESIDENTIAL_SNI:
            skipped["residential (--skip-residential)"] += 1
            continue
        bankrupt = r["event_type"].startswith("BANKRUPTCY")
        if r.get("report_period_end") and r.get("event_date"):
            age = (date.fromisoformat(r["event_date"]) - date.fromisoformat(r["report_period_end"])).days / 365.25
            r["report_age_years"] = round(age, 1)
            if age > 2 and tier <= 2:
                reasons.append(f"report is {age:.1f} years older than the {'bankruptcy' if bankrupt else 'liquidation'}"
                               f"; property may have been sold since")
        sni = r.get("sni_code") or ""
        r.update({
            "property_tier": tier,
            "property_evidence": TIER_LABELS[tier],
            "evidence_reasons": reasons,
            "property_use": SNI_PROPERTY_USE.get(sni) or r.get("sni_group"),
            "property_designation_hint": designation_hint(r),
            "acquirable_via": "bankruptcy estate (trustee sells)" if bankrupt else "liquidation (liquidator sells)",
            "days_since_event": (as_of - date.fromisoformat(r["event_date"])).days if r.get("event_date") else None,
            "contact_hint": contact_hint(r.get("address_raw")),
        })
        r["next_step"] = next_step(r)
        rows.append(r)

    if rows and not args.no_geocode:
        # Location = the asset's address when one is found, else the company's address (asset_location.py).
        print(f"Locating the property of {len(rows)} companies (cached lookups are instant, new ones ~1 s each) ...",
              file=sys.stderr)
        scb = load_scb(args.scb_file, {r["org_number"] for r in rows}) if args.scb_file.exists() else {}
        cache = Cache(args.cache_db)
        geo = Geocoder(cache)
        idx = open_index(args.index_db) if args.index_db.exists() else None
        for i, r in enumerate(rows, 1):
            text = None
            if idx is not None:
                try:
                    text = report_text(cache, idx, r["org_number"])
                except Exception as ex:  # one unreadable report should not stop the run
                    print(f"  report text failed {r['org_number']}: {ex}", file=sys.stderr)
            moved = (r.get("lat"), r.get("lon"))
            r.update(locate_asset(r, scb.get(r["org_number"]), text, geo))
            if (r.get("lat"), r.get("lon")) != moved:
                for k in GRID_FIELDS:
                    r.pop(k, None)
                if r.get("lat") is not None:
                    try:
                        r.update(grid_lookup(cache, r["lat"], r["lon"]))
                    except Exception as ex:  # one failed lookup should not stop the run
                        r["grid_note"] = f"grid lookup failed: {ex}"
            if i % 20 == 0:
                print(f"  {i}/{len(rows)}", file=sys.stderr)

    rows.sort(key=lambda r: (r["property_tier"], r.get("sni_code") in RESIDENTIAL_SNI,
                             -(r.get("spare_mw_high_consumption") or -1),
                             -(r.get("buildings_land_sek") or r.get("tangible_assets_sek") or 0), r["name"]))
    jp, cp, dp = write_outputs(rows, args.out_dir, f"acquirable_{stem_date}")

    tiers = Counter(r["property_evidence"] for r in rows)
    print(f"\n{len(rows)} companies with acquirable property: "
          + ", ".join(f"{TIER_LABELS[t]} {tiers[TIER_LABELS[t]]}" for t in sorted(TIER_LABELS) if tiers[TIER_LABELS[t]]),
          file=sys.stderr)
    print("Skipped: " + ", ".join(f"{k} {v}" for k, v in skipped.most_common()), file=sys.stderr)
    for r in rows[:20]:
        value = r.get("buildings_land_sek") or r.get("tangible_assets_sek")
        mw = r.get("spare_mw_text")
        grid = f"{r.get('substation')} {mw} MW spare" if mw else (r.get("grid_owner") or "")
        print(f"  {r['property_evidence']:<18} {r['name'][:36]:<36} {(r.get('city') or '')[:14]:<14} "
              f"{f'{value / 1e6:6.2f} MSEK' if value else ' ' * 11}  {grid}", file=sys.stderr)
    print(f"\nWrote {cp} and {jp.name} (EnergyAds listing scheme, contact instead of url)\nWrote {dp} (all fields)",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
