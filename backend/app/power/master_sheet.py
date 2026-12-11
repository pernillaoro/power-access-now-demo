"""
Normalise the team's master sheet of vacant premises into a listing file for the loader.

    python -m app.power.master_sheet "../docs/Lediga lokaler med mycket el – Lokalguiden.xlsx"
    python -m app.power.master_sheet SHEET.xlsx --geocode      # also look up coordinates (Nominatim, cached)

Reads the "Master" tab (one row per listing, many sources) and writes
data/master_listings.csv with the loader's columns (see app.power.ingest), plus:

    power_flags   the sheet's flags, e.g. "datacenter,transformer"
    sheet_kw      the sheet's normalised connection in kW (amps at 400 V, cos φ 0.95)
    sheet_stated  the figure as the sheet states it, e.g. "1000 A" or "5 MW"

The listing text is the sheet's power excerpt, so the classifier reads it like any
other listing. Rows already in a hand-curated file (same link) are left out: the
curated row is richer. Rows with the same street address and a matching town as a
curated site get that site's city, so they join it instead of making a duplicate.

Corrections: data/master_overrides.csv (url, address, town, exclude, reason) fixes rows
by link after checking the listing page, e.g. a heading used as the address, or a
listing outside Sweden (exclude = yes). They are applied before matching and geocoding.

Coordinates: with --geocode, rows with a power figure or flag are looked up on
OpenStreetMap Nominatim (one request a second; results kept in
data/geocode_cache.json, so reruns are free). Other rows are stored without
coordinates and flagged "complete" in the database.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from app import config
from app.power.ingest import LISTING_FILES, fold, read_csv

OUT_NAME = "master_listings.csv"
OVERRIDES = "master_overrides.csv"
GEOCODE_CACHE = "geocode_cache.json"
USER_AGENT = "EnergyAds/0.1 (hackathon prototype; site power map)"
COLUMNS = [
    "url", "text", "source", "source_id", "address", "city", "area_name", "lat", "lon", "geo_precision",
    "size_min_m2", "size_max_m2", "deal_type", "locale_types", "published_on", "summary",
    "power_flags", "sheet_kw", "sheet_stated", "text_is_excerpt",
]
DEAL = {"rent": "rent", "buy": "sale", "buy (land)": "sale"}
# Domain -> source name used in the database.
SOURCES = {
    "objektvision.se": "objektvision", "lokalguiden.se": "lokalguiden", "svenskfast.se": "svenskfast",
    "castellum.se": "castellum", "ludvig.se": "ludvig", "vasakronan.se": "vasakronan", "catena.se": "catena",
    "np3fastigheter.se": "np3", "corem.se": "corem", "platzer.se": "platzer", "fabege.se": "fabege",
    "wihlborgs.se": "wihlborgs", "sagaxlokaler.se": "sagax", "bolagsplatsen.se": "bolagsplatsen",
    "ledigalokaler.newsec.se": "newsec", "al.se": "atrium-ljungberg",
}


def city_of(town: str | None) -> str | None:
    """'Akalla, Sollentuna' -> 'Sollentuna'; 'Frösön Östersund' -> 'Östersund' (municipality last)."""
    if not town:
        return None
    t = town.strip()
    if "," in t:
        return t.rsplit(",", 1)[1].strip() or None
    return t.split()[-1] if t.split() else None


SIZE_IN_ADDRESS = re.compile(r"\s*\(\s*[\d\s]+\s*(?:kvm|m²|m2)\s*\)")
# "Torshamnsgatan 48 - Corem Property Group", "… - Bolagsplatsen.se": the publisher, not the place.
PUBLISHER_SUFFIX = re.compile(r"\s+-\s+[^-]*(?:Property Group|Fastigheter|\.se)\s*$", re.I)


def split_address(address: str | None, town: str | None) -> tuple[str | None, str | None]:
    """'Gränsbovägen 8 (4428 kvm), Stockholm, Södertälje' with no town -> ('Gränsbovägen 8', 'Stockholm, Södertälje')."""
    address = PUBLISHER_SUFFIX.sub("", address).strip() if address else address
    if address and not town and "," in address:
        first, rest = address.split(",", 1)
        if re.search(r"\d", first):
            return SIZE_IN_ADDRESS.sub("", first).strip(), rest.strip() or None
    return (SIZE_IN_ADDRESS.sub("", address).strip() if address else None), town


def town_from_url(url: str, address: str | None = None) -> str | None:
    """Some links name the place:
    corem.se/lediga-lokaler/stockholm/kista/…  -> 'Kista, Stockholm'
    lokalguiden.se/lokal/55-kistagången-12-kista (address 'Kistagången 12') -> 'Kista'"""
    slug = fold(urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1]))
    if "lokalguiden.se/lokal/" in url and address and f" {fold(address)} " in f" {slug} ":
        tail = f" {slug} ".split(f" {fold(address)} ", 1)[1].strip()
        return tail.title() if tail and not tail.isdigit() else None
    m = re.search(r"corem\.se/lediga-lokaler/([a-z0-9-]+)/([a-z0-9-]+)/", url)
    if not m:
        return None
    city, area = (p.replace("-", " ").title() for p in m.groups())
    return f"{area}, {city}" if area != city else city


def same_town(a: str | None, b: str | None) -> bool:
    """One town's words contained in the other's: 'Byske' / 'Byske Skellefteå'. Not merely a
    shared word, which 'Södermalm, Stockholm' and 'Kungsholmen, Stockholm' also have."""
    wa, wb = set(fold(a).split()), set(fold(b).split())
    return bool(wa and wb) and (wa <= wb or wb <= wa)


def unify_towns(rows: list[dict]) -> int:
    """Give rows at the same street address in the same town one city, so they make one site
    however the town was written. A curated site's city wins, else the most common one."""
    by_address: dict[str, list[dict]] = {}
    for r in rows:
        if r["address"] and re.search(r"\d", r["address"]) and r["area_name"]:
            by_address.setdefault(fold(r["address"]), []).append(r)
    changed = 0
    for group in by_address.values():
        clusters: list[list[dict]] = []
        for r in group:
            home = next((c for c in clusters if any(same_town(r["area_name"], o["area_name"]) for o in c)), None)
            if home is None:
                clusters.append([r])
            else:
                home.append(r)
        for c in clusters:
            cities = [r["city"] for r in c if r["_joined"]] or [r["city"] for r in c]
            city = max(set(cities), key=cities.count)
            for r in c:
                if r["city"] != city:
                    r["city"] = city
                    changed += 1
    return changed


def source_of(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    return SOURCES.get(host, host.removesuffix(".se") or "sheet")


def read_master(path: Path) -> list[dict]:
    import openpyxl  # only needed here: pip install openpyxl (or the "data" extra)

    ws = openpyxl.load_workbook(path, read_only=True)["Master"]
    rows = ws.iter_rows(values_only=True)
    head = [str(h).strip() for h in next(rows)]
    return [dict(zip(head, r)) for r in rows if any(v not in (None, "") for v in r)]


def curated_index() -> tuple[set[str], dict[str, list[dict]]]:
    urls, by_address = set(), {}
    for name in LISTING_FILES:
        if name == OUT_NAME or not (config.DATA_DIR / name).exists():
            continue
        for r in read_csv(config.DATA_DIR / name):
            urls.add(r["url"])
            if r.get("address"):
                by_address.setdefault(fold(r["address"]), []).append(r)
    return urls, by_address


def same_place(town: str | None, curated: dict) -> bool:
    words = set(fold(town).split())
    return bool(words & set(fold(f"{curated.get('city')} {curated.get('area_name')}").split()))


def read_overrides(path: Path | None = None) -> dict[str, dict]:
    path = path or config.DATA_DIR / OVERRIDES
    return {r["url"]: r for r in read_csv(path)} if path.exists() else {}


def excluded_urls() -> set[str]:
    return {u for u, r in read_overrides().items() if (r.get("exclude") or "").strip().lower() == "yes"}


def normalise(rows: list[dict], overrides: dict[str, dict] | None = None) -> tuple[list[dict], dict]:
    curated_urls, curated_by_address = curated_index()
    overrides = read_overrides() if overrides is None else overrides
    out, report = [], {"rows": len(rows), "skipped_curated": 0, "joined_curated": 0, "excluded": 0, "corrected": 0}
    for r in rows:
        url = (r.get("Link") or "").strip() or f"sheet:master/{r.get('Rank')}"
        if url in curated_urls:
            report["skipped_curated"] += 1
            continue
        fix = overrides.get(url, {})
        if (fix.get("exclude") or "").strip().lower() == "yes":
            report["excluded"] += 1
            continue
        address = (r.get("Address") or "").strip() or None
        town = (r.get("Town / area") or "").strip() or None
        address, town = split_address(address, town)
        town = town or town_from_url(url, address)
        if fix:
            report["corrected"] += 1
            address = (fix.get("address") or "").strip() or (None if fix.get("town") else address)
            town = (fix.get("town") or "").strip() or town
        city = city_of(town)
        match = next((c for c in curated_by_address.get(fold(address), []) if same_place(town, c)), None) if address else None
        if match:
            city = match["city"]
            report["joined_curated"] += 1
        deal = (r.get("Rent / Buy") or "").strip().lower()
        size = r.get("Size m²")
        flags = [f.strip() for f in str(r.get("Power flags") or "").split(",") if f.strip()]
        stated = (r.get("Stated connection") or "").strip() or None
        summary = f"Sheet: {stated}" + (" (amps at 400 V)" if stated and stated.endswith("A") else "") if stated else None
        out.append({
            "url": url,
            "text": (r.get("Power text from listing") or "").strip(),
            "source": source_of(url) if url.startswith("http") else "sheet",
            "source_id": "",
            "address": address,
            "city": city,
            "area_name": town,
            "size_min_m2": size,
            "size_max_m2": size,
            "deal_type": DEAL.get(deal, "unknown"),
            "locale_types": "Land" if "land" in deal else "",
            "published_on": r.get("Published") or "",
            "summary": summary,
            "power_flags": ",".join(flags),
            "sheet_kw": r.get("Connection kW (normalised)") or "",
            "sheet_stated": stated or "",
            "text_is_excerpt": "yes",
            "lat": "", "lon": "", "geo_precision": "",
            "_joined": bool(match),  # takes the curated site's coordinates
        })
    report["towns_unified"] = unify_towns(out)
    report["written"] = len(out)
    return out, report


# ---- geocoding ---------------------------------------------------------------------------------------
PRECISION = {"house": "address", "building": "address", "road": "street"}
SWEDEN_BBOX = (55.0, 69.2, 10.5, 24.3)  # lat min/max, lon min/max: anything outside is a wrong hit


def in_sweden(lat: float, lon: float) -> bool:
    return SWEDEN_BBOX[0] <= lat <= SWEDEN_BBOX[1] and SWEDEN_BBOX[2] <= lon <= SWEDEN_BBOX[3]


def nominatim(query: str) -> list | None:
    qs = urllib.parse.urlencode({"q": query, "format": "jsonv2", "countrycodes": "se", "limit": 1})
    req = urllib.request.Request(f"https://nominatim.openstreetmap.org/search?{qs}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        hits = json.loads(resp.read().decode())
    time.sleep(1.1)  # Nominatim usage policy: at most one request a second
    if not hits:
        return None
    h = hits[0]
    lat, lon = float(h["lat"]), float(h["lon"])
    return [lat, lon, PRECISION.get(h.get("addresstype"), "area")] if in_sweden(lat, lon) else None


def geocode(rows: list[dict], cache_path: Path, everything: bool = False, offline: bool = False) -> dict:
    """Look up coordinates; by default only for rows with a power signal (everything=True: all).
    offline=True: use only what the cache already holds (no network, cache not written)."""
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    done = {"looked_up": 0, "found": 0, "missing": 0}
    try:
        for r in rows:
            if r["_joined"] or not (everything or r["sheet_kw"] or r["power_flags"]) or not (r["address"] or r["area_name"]):
                continue
            queries = [q for q in (
                f"{r['address']}, {r['city']}" if r["address"] and r["city"] else None,
                f"{r['address']}, {r['area_name']}" if r["address"] and r["area_name"] else None,
                r["area_name"],
                r["city"] if r["city"] != r["area_name"] else None,
            ) if q]
            for i, q in enumerate(queries):
                if q not in cache and offline:
                    break
                if q not in cache:
                    cache[q] = nominatim(q)
                    done["looked_up"] += 1
                    if done["looked_up"] % 50 == 0:  # keep progress if the run stops
                        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
                        print(f"  {done['looked_up']} looked up", flush=True)
                if cache[q]:
                    lat, lon, precision = cache[q]
                    r["lat"], r["lon"] = lat, lon
                    r["geo_precision"] = "area" if q in (r["area_name"], r["city"]) else precision
                    break
            done["found" if r["lat"] != "" else "missing"] += 1
    finally:
        if not offline:
            cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    return done


def write_csv(rows: list[dict], path: Path) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r[k]) for k in COLUMNS})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xlsx", type=Path)
    ap.add_argument("--out", type=Path, default=config.DATA_DIR / OUT_NAME)
    ap.add_argument("--geocode", action="store_true", help="Look up coordinates for rows with a power signal")
    ap.add_argument("--geocode-all", action="store_true", help="Look up coordinates for every row (slow: 1 request/s)")
    ap.add_argument("--offline", action="store_true", help="With --geocode(-all): only use the cache, no lookups")
    ap.add_argument("--cache", type=Path, default=config.DATA_DIR / GEOCODE_CACHE, help="Geocode cache file")
    args = ap.parse_args()
    rows, report = normalise(read_master(args.xlsx))
    if args.geocode or args.geocode_all:
        report["geocode"] = geocode(rows, args.cache, everything=args.geocode_all, offline=args.offline)
    write_csv(rows, args.out)
    print(json.dumps(report), "->", args.out)


if __name__ == "__main__":
    main()
