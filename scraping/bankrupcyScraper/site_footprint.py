#!/usr/bin/env python3
"""
site_footprint.py - for companies found by konkurs_watch.py, estimate how much
physical space / power they likely used, where it was, and how much spare grid
capacity Vattenfall reports at that spot.

Pipeline
    1. Read the konkurs_watch output (--events).
    2. Join SCB's open company file for industry code (SNI) and SCB's address.
    3. Find each company's latest digital annual report in Bolagsverket's
       open bulk files and read buildings/land, machinery, staff, revenue and
       the business description. Only the needed bytes are fetched (HTTP Range).
    4. Score the physical footprint (transparent points, see score_footprint).
    5. For companies with a medium or large footprint: pick the most plausible
       site address, geocode it (OpenStreetMap Nominatim, 1 request/s) and look
       it up in Vattenfall's open capacity map.

Usage
    python site_footprint.py --events out/konkurs_events_2026-11-30.jsonl
    python site_footprint.py --events ... --min-class small      # geocode more companies
    python site_footprint.py --events ... --index-from 2023      # look further back for reports

Outputs (in --out-dir)
    sites_<events-date>.jsonl / .csv   one row per company, ranked
    energyads_<events-date>.csv        located companies as EnergyAds listings; load with
                                       `python -m app.power.ingest --input <file>` in EnergyAds

Site notation follows EnergyAds (docs/site-power-schema.md there): address, city,
lat, lon, geo_precision (empty = exact, 'address' = geocoded street address,
'street' = the street only, 'area' = town or postcode only), property_types.

Sources (attribute when reusing)
    Bolagsverket bulk files (companies, annual reports), SCB company file,
    Vattenfall Eldistribution capacity map (indicative, non-binding),
    OpenStreetMap Nominatim (geocoding, data (c) OpenStreetMap contributors).

Known limits - read these
    * Spare capacity is per Vattenfall substation area, not per address, and it is
      today's figure. Power released by a bankrupt company is not reflected in it.
      A large former user is a lead for taking over its existing connection
      (ask the grid company / bankruptcy trustee for the subscription size).
    * Only Vattenfall publishes capacity. Elsewhere you get the grid owner at best.
    * Many bankrupt companies use a lawyer's c/o address. The site address is then
      only as good as SCB's address or the town where the annual report was signed
      (see address_source and geo_precision).
    * Annual reports exist digitally only for companies that filed them digitally;
      many companies stop filing before bankruptcy.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import math
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from httprange import HttpRangeFile, http_get, remote_size

ARSRED_BASE = "https://vardefulla-datamangder.bolagsverket.se/arsredovisningar-bulkfiler/arsredovisningar"
SCB_URL = "https://vardefulla-datamangder.bolagsverket.se/scb/scb_bulkfil.zip"
ARCGIS = "https://services-eu1.arcgis.com/dVRL7HtXQT22fiCW/arcgis/rest/services"
LAYER_CAPACITY = f"{ARCGIS}/Kategori_Lokalnät_260527/FeatureServer/1"     # Elkonsumtion hög
LAYER_NO_INFO = f"{ARCGIS}/Kategori_Lokalnät_260527/FeatureServer/7"      # Lokalnät utan information
LAYER_CONCESSIONS = f"{ARCGIS}/områdeskoncessioner_260519_ExportFeatures/FeatureServer/39"
NOMINATIM = "https://nominatim.openstreetmap.org/search"

# Annual report facts we read (se-gen-base taxonomy), output name -> tag
FACTS = {
    "employees": "MedelantaletAnstallda",
    "revenue_sek": "Nettoomsattning",
    "buildings_land_sek": "ByggnaderMark",
    "machinery_sek": "MaskinerAndraTekniskaAnlaggningar",
    "equipment_sek": "InventarierVerktygInstallationer",
    "leasehold_improvements_sek": "ForbattringsutgifterAnnansFastighet",
    "construction_in_progress_sek": "PagaendeNyanlaggningarForskottMateriellaAnlaggningstillgangar",
    "tangible_assets_sek": "MateriellaAnlaggningstillgangar",
    "inventory_sek": "VarulagerMm",
    "total_assets_sek": "Tillgangar",
}

# SNI 2-digit divisions that usually mean large premises and/or high power use
SPACE_INTENSIVE_SNI = {
    **{f"{d:02d}": "agriculture/forestry" for d in (1, 2, 3)},
    **{f"{d:02d}": "mining" for d in range(5, 10)},
    **{f"{d:02d}": "manufacturing" for d in range(10, 34)},
    "35": "energy", "36": "water", "37": "sewage", "38": "waste/recycling", "39": "remediation",
    "45": "vehicle trade/workshop", "46": "wholesale/warehouse", "52": "warehousing/logistics",
    "55": "hotel", "63": "data processing/hosting", "77": "rental/leasing", "93": "sports/leisure facility",
}
# Industry group -> EnergyAds property type names (inferred from the industry code, not a listing)
SNI_PROPERTY_TYPES = {
    "agriculture/forestry": ["Land"], "mining": ["Industrial premises", "Land"],
    "manufacturing": ["Production premises"], "energy": ["Industrial premises"],
    "water": ["Industrial premises"], "sewage": ["Industrial premises"],
    "waste/recycling": ["Industrial premises", "Land"], "remediation": ["Land"],
    "vehicle trade/workshop": ["Workshop"], "wholesale/warehouse": ["Warehouse"],
    "warehousing/logistics": ["Logistics", "Warehouse"], "hotel": ["Hotel"],
    "data processing/hosting": ["Server hall"], "rental/leasing": ["Warehouse"],
    "sports/leisure facility": ["Gym"],
}
SPACE_WORDS = re.compile(
    r"\b(lokal\w*|fabrik\w*|verkstad\w*|lager\w*|produktion\w*|tillverk\w*|anläggning(?!sarbete)\w*|fastighet\w*|"
    r"kvm|m2|kvadratmeter|hall\w*|kyl\w*|frys\w*|tryckeri\w*|gjuteri\w*|såg\w*|industri\w*)\b",
    re.IGNORECASE,
)
# Addresses that are not where the company operated: lawyers, accountants, digital mailboxes, unknown
LAWYERISH = re.compile(r"advokat|juridik|konkurs|förvalt|redovisning|revision|standardbolag|bolagsbyrå|law\b|"
                       r"kivra|okänd",
                       re.IGNORECASE)
BOX_RE = re.compile(r"\bbox\s*\d+\b", re.IGNORECASE)

CLASS_ORDER = {"large": 3, "medium": 2, "small": 1, "unknown": 0}

FIELDS = [
    "org_number", "org_number_formatted", "name", "event_type", "event_date",
    "footprint_class", "footprint_score", "footprint_reasons",
    "sni_code", "sni_group",
    "report_period_end", *FACTS.keys(), "space_keywords", "business_text", "report_signed_in",
    "address", "postal_code", "city", "address_source", "lat", "lon", "geo_precision", "property_types",
    "grid_owner", "substation", "spare_mw_high_consumption", "spare_mw_text", "years_to_connection", "grid_note",
]


# --- cache -------------------------------------------------------------------
class Cache:
    """Small thread-safe sqlite key/value cache for HTTP lookups."""

    def __init__(self, path: Path):
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.con.execute("CREATE TABLE IF NOT EXISTS kv (ns TEXT, k TEXT, v TEXT, PRIMARY KEY (ns, k))")

    def get(self, ns: str, key: str):
        with self.lock:
            row = self.con.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, ns: str, key: str, value) -> None:
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO kv VALUES (?, ?, ?)", (ns, key, json.dumps(value, ensure_ascii=False)))
            self.con.commit()


# --- annual report index -------------------------------------------------------
def open_index(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, check_same_thread=False)
    con.executescript(
        "CREATE TABLE IF NOT EXISTS weeks (year INT, week INT, parts INT, final INT, PRIMARY KEY (year, week));"
        "CREATE TABLE IF NOT EXISTS reports (orgnr TEXT, period_end TEXT, year INT, week INT, url TEXT, member TEXT);"
        "CREATE INDEX IF NOT EXISTS reports_orgnr ON reports (orgnr);"
    )
    return con


def list_batch(url: str, size: int, year: int, week: int) -> list[tuple]:
    with zipfile.ZipFile(HttpRangeFile(url, size)) as zf:
        out = []
        for name in zf.namelist():
            m = re.fullmatch(r"(\d{10})_(\d{4}-\d{2}-\d{2})\.zip", name)
            if m:
                out.append((m.group(1), m.group(2), year, week, url, name))
        return out


def scan_week(year: int, week: int) -> tuple[int, list]:
    """Batches are named <year>/<week>_<part>.zip, part 1, 2, ... until the first missing one."""
    rows, part = [], 1
    while True:
        url = f"{ARSRED_BASE}/{year}/{week}_{part}.zip"
        size = remote_size(url)
        if size is None:
            return part - 1, rows
        rows.extend(list_batch(url, size, year, week))
        part += 1


def update_index(con: sqlite3.Connection, from_year: int, today: date, workers: int) -> None:
    done = {(y, w) for y, w in con.execute("SELECT year, week FROM weeks WHERE final = 1")}
    todo = []
    for year in range(from_year, today.year + 1):
        for week in range(1, 54):
            try:
                monday = date.fromisocalendar(year, week, 1)
            except ValueError:
                continue
            if monday > today + timedelta(days=7) or (year, week) in done:
                continue
            todo.append((year, week, monday < today - timedelta(days=21)))
    if not todo:
        return
    print(f"Indexing annual report batches for {len(todo)} weeks ...", file=sys.stderr)
    lock = threading.Lock()
    counter = {"n": 0}

    def work(item):
        year, week, final = item
        parts, rows = scan_week(year, week)
        with lock:
            con.execute("DELETE FROM reports WHERE year = ? AND week = ?", (year, week))
            con.executemany("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?)", rows)
            con.execute("INSERT OR REPLACE INTO weeks VALUES (?, ?, ?, ?)", (year, week, parts, int(final)))
            con.commit()
            counter["n"] += 1
            if counter["n"] % 10 == 0:
                print(f"  {counter['n']}/{len(todo)} weeks indexed", file=sys.stderr)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(work, todo))


def latest_report(con: sqlite3.Connection, orgnr: str) -> Optional[tuple[str, str, str]]:
    row = con.execute(
        "SELECT period_end, url, member FROM reports WHERE orgnr = ? "
        "ORDER BY period_end DESC, year DESC, week DESC LIMIT 1",
        (orgnr,),
    ).fetchone()
    return row


# --- iXBRL parsing --------------------------------------------------------------
CONTEXT_RE = re.compile(r"<xbrli:context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</xbrli:context>", re.S)
TAG_RE = re.compile(r"<ix:(nonFraction|nonNumeric)\b([^>]*)>(.*?)</ix:\1>", re.S)
ATTR_RE = re.compile(r"([\w:-]+)=\"([^\"]*)\"")
STRIP_TAGS = re.compile(r"<[^>]+>")


def parse_number(text: str, attrs: dict) -> Optional[float]:
    raw = re.sub(r"[\s\u00a0]", "", text)
    fmt = attrs.get("format", "").split(":")[-1].lower()
    if raw in ("", "-", "–") or "zero" in fmt:
        return 0.0
    if fmt.endswith("comma") or "commadecimal" in fmt or "comma-decimal" in fmt:
        raw = raw.replace(".", "").replace(",", ".")  # e.g. numspacecomma: '1 234,5'
    else:
        raw = raw.replace(",", "")                     # e.g. numdotdecimal: '1,234.5'
    try:
        value = float(raw) * 10 ** int(attrs.get("scale", "0") or 0)
    except ValueError:
        return None
    return -value if attrs.get("sign") == "-" else value


def parse_report(xhtml: str, period_end: str) -> dict:
    current = set()
    for cid, body in CONTEXT_RE.findall(xhtml):
        if "segment" in body or "scenario" in body:
            continue
        ends = re.findall(r"<xbrli:(?:instant|endDate)>\s*([\d-]+)\s*<", body)
        if ends and ends[-1] == period_end:
            current.add(cid)
    out, text = {}, {}
    for kind, attr_str, inner in TAG_RE.findall(xhtml):
        attrs = dict(ATTR_RE.findall(attr_str))
        name = attrs.get("name", "").split(":")[-1]
        if attrs.get("contextRef") not in current:
            continue
        if kind == "nonFraction":
            if name in FACTS.values() and name not in out:
                v = parse_number(STRIP_TAGS.sub("", inner), attrs)
                if v is not None:
                    out[name] = v
        elif name in ("AllmantVerksamheten", "UndertecknandeArsredovisningOrt"):
            value = re.sub(r"\s+", " ", STRIP_TAGS.sub(" ", inner)).strip()
            value = re.sub(r"^Allmänt om verksamheten\s*", "", value, flags=re.IGNORECASE)
            if len(value) > len(text.get(name, "")):  # the heading is sometimes tagged separately
                text[name] = value
    if "UndertecknandeArsredovisningOrt" not in text:  # signing place often has its own context
        m = re.search(r"name=\"se-gen-base:UndertecknandeArsredovisningOrt\"[^>]*>(.*?)</ix:nonNumeric>", xhtml, re.S)
        if m:
            text["UndertecknandeArsredovisningOrt"] = STRIP_TAGS.sub("", m.group(1)).strip()
    rec = {k: out.get(tag) for k, tag in FACTS.items()}
    rec["business_text"] = text.get("AllmantVerksamheten")
    rec["report_signed_in"] = text.get("UndertecknandeArsredovisningOrt")
    return rec


_zip_cache: dict[str, zipfile.ZipFile] = {}
_zip_locks: dict[str, threading.Lock] = {}
_zip_guard = threading.Lock()


def read_report_xhtml(url: str, member: str) -> Optional[str]:
    """The iXBRL document of one annual report inside a remote batch zip."""
    with _zip_guard:
        lock = _zip_locks.setdefault(url, threading.Lock())
    with lock:  # one range reader per batch zip, used by one thread at a time
        zf = _zip_cache.get(url)
        if zf is None:
            zf = zipfile.ZipFile(HttpRangeFile(url))
            _zip_cache[url] = zf
        data = zf.read(member)
    with zipfile.ZipFile(io.BytesIO(data)) as inner:
        names = [n for n in inner.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))]
        return inner.read(names[0]).decode("utf-8", "replace") if names else None


def report_plain_text(xhtml: str) -> str:
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", xhtml, flags=re.S)
    text = html.unescape(STRIP_TAGS.sub(" ", text))
    return re.sub(r"\s+", " ", text).strip()


def fetch_report(url: str, member: str, period_end: str) -> dict:
    xhtml = read_report_xhtml(url, member)
    if xhtml is None:
        return {}
    rec = parse_report(xhtml, period_end)
    rec["report_period_end"] = period_end
    return rec


# --- SCB company file ------------------------------------------------------------
def load_scb(path: Path, orgnrs: set[str]) -> dict[str, dict]:
    hits = {}
    with zipfile.ZipFile(path) as zf:
        member = zf.namelist()[0]
        with io.TextIOWrapper(zf.open(member), encoding="latin-1", newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                o = row.get("PeOrgNr", "")[-10:]
                if o in orgnrs:
                    hits[o] = row
    return hits


# --- scoring ---------------------------------------------------------------------
def score_footprint(rec: dict) -> tuple[int, str, list[str]]:
    pts, why = 0, []

    def add(n, reason):
        nonlocal pts
        pts += n
        why.append(f"+{n} {reason}")

    b, m = rec.get("buildings_land_sek") or 0, rec.get("machinery_sek") or 0
    emp, rev = rec.get("employees") or 0, rec.get("revenue_sek") or 0
    if b >= 1_000_000:
        add(3, f"owns buildings/land {b/1e6:.1f} MSEK")
    elif b > 0:
        add(1, f"owns buildings/land {b/1e3:.0f} kSEK")
    if m >= 500_000:
        add(2, f"machinery {m/1e6:.1f} MSEK")
    if (rec.get("leasehold_improvements_sek") or 0) >= 500_000:
        add(1, "fitted out rented premises")
    if emp >= 50:
        add(3, f"{emp:.0f} employees")
    elif emp >= 10:
        add(2, f"{emp:.0f} employees")
    elif emp >= 3:
        add(1, f"{emp:.0f} employees")
    if rev >= 20_000_000:
        add(1, f"revenue {rev/1e6:.0f} MSEK")
    if rec.get("sni_group"):
        add(2, f"industry: {rec['sni_group']}")
    if rec.get("space_keywords"):
        add(1, f"text mentions {rec['space_keywords']}")
    known = rec.get("report_period_end") or rec.get("sni_code")
    cls = "large" if pts >= 6 else "medium" if pts >= 3 else "small" if known else "unknown"
    return pts, cls, why


# --- site address and geocoding ---------------------------------------------------
def pick_site(scb: Optional[dict], address_raw: Optional[str], signed_in: Optional[str]) -> dict:
    """Most plausible site address, in EnergyAds' notation (address, city) plus postal_code."""
    def site(address: str, postal: str, city: str, source: str) -> dict:
        return {"address": address.strip().title(), "postal_code": postal.strip(), "city": city.strip().title(),
                "address_source": source}

    cands = []
    if scb:
        cands.append(("SCB", scb.get("COAdress", ""), scb.get("Gatuadress", ""), scb.get("PostNr", ""), scb.get("PostOrt", "")))
    if address_raw and address_raw.count("$") >= 3:
        street, co, city, postal = (address_raw.split("$") + [""] * 4)[:4]
        cands.append(("Bolagsverket", co, street, postal, city))
    for src, co, street, postal, city in cands:
        if not co.strip() and not LAWYERISH.search(street) and not BOX_RE.search(street) and street.strip():
            return site(street, postal, city, src)
    for src, co, street, postal, city in cands:  # c/o a person or firm that is not obviously a lawyer
        if co.strip() and not LAWYERISH.search(co + street) and not BOX_RE.search(street) and street.strip():
            return site(street, postal, city, f"{src} (c/o address)")
    if signed_in:
        return site("", "", signed_in, "town where the annual report was signed")
    if cands:
        src, co, street, postal, city = cands[0]
        return site("", postal, city, f"{src} (lawyer or c/o address, town likely not the site)")
    return site("", "", "", "none")


MAX_STREET_KM = 15  # a street hit further than this from its postcode/town is a different street


def km_between(a: dict, b: dict) -> float:
    dlat = (a["lat"] - b["lat"]) * 111.2
    dlon = (a["lon"] - b["lon"]) * 111.2 * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return math.hypot(dlat, dlon)


class Geocoder:
    def __init__(self, cache: Cache):
        self.cache, self.last = cache, 0.0

    def _query(self, params: dict) -> Optional[dict]:
        key = json.dumps(params, sort_keys=True, ensure_ascii=False)
        hit = self.cache.get("nominatim", key)
        if hit is not None:
            return hit or None
        time.sleep(max(0.0, 1.1 - (time.time() - self.last)))  # Nominatim policy: max 1 request/s
        self.last = time.time()
        url = NOMINATIM + "?" + urllib.parse.urlencode({**params, "countrycodes": "se", "format": "jsonv2", "limit": 1})
        try:
            res = json.loads(http_get(url))
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            print(f"  geocode failed {params}: {e}", file=sys.stderr)
            return None
        val = {"lat": float(res[0]["lat"]), "lon": float(res[0]["lon"])} if res else {}
        self.cache.put("nominatim", key, val)
        return val or None

    def search(self, query: str, limit: int = 5) -> list[dict]:
        """Free-text search; each hit has lat, lon, category, type, name."""
        key = f"{query}|{limit}"
        hit = self.cache.get("nominatim_search", key)
        if hit is not None:
            return hit
        time.sleep(max(0.0, 1.1 - (time.time() - self.last)))  # Nominatim policy: max 1 request/s
        self.last = time.time()
        url = NOMINATIM + "?" + urllib.parse.urlencode({"q": query, "countrycodes": "se", "format": "jsonv2",
                                                        "limit": limit})
        try:
            res = json.loads(http_get(url))
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            print(f"  geocode failed {query!r}: {e}", file=sys.stderr)
            return []
        hits = [{"lat": float(x["lat"]), "lon": float(x["lon"]), "category": x.get("category"),
                 "type": x.get("type"), "name": x.get("name") or ""} for x in res]
        self.cache.put("nominatim_search", key, hits)
        return hits

    def locate(self, site: dict) -> tuple[Optional[dict], Optional[str]]:
        """Return (position, geo_precision) with EnergyAds' precision values."""
        street = BOX_RE.sub("", site["address"]).strip(" ,")
        city, postal = site["city"], site["postal_code"]
        street_level = "address" if re.search(r"\d", street) else "street"
        tries = []
        if street and city:
            tries.append((street_level, {"street": street, "city": city, **({"postalcode": postal} if postal else {})}))
            tries.append((street_level, {"street": street, "city": city}))
        if street and postal:  # the postal town is often not a town OpenStreetMap knows (e.g. 'Saltsjö-Boo')
            tries.append((street_level, {"street": street, "postalcode": postal}))
        if postal:
            if city:
                tries.append(("area", {"postalcode": postal, "city": city}))
            tries.append(("area", {"postalcode": postal}))
        if city:
            tries.append(("area", {"city": city}))
        anchor = None
        for level, params in tries:
            hit = self._query(params)
            if not hit:
                continue
            if level != "area" and (postal or city):
                # A street hit must be near the postcode/town: Nominatim may return the same
                # street name in another town.
                if anchor is None:
                    anchor = (self._query({"postalcode": postal}) if postal else None) or \
                             (self._query({"city": city}) if city else None) or {}
                if anchor and km_between(hit, anchor) > MAX_STREET_KM:
                    continue
            return hit, level
        return None, None


# --- Vattenfall capacity map --------------------------------------------------------
def arcgis_point(cache: Cache, layer: str, lat: float, lon: float) -> list[dict]:
    key = f"{layer}|{lat:.5f},{lon:.5f}"
    hit = cache.get("arcgis", key)
    if hit is not None:
        return hit
    params = {
        "geometry": json.dumps({"x": lon, "y": lat}), "geometryType": "esriGeometryPoint", "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", "outFields": "*", "returnGeometry": "false", "f": "json",
    }
    url = urllib.parse.quote(f"{layer}/query", safe=":/") + "?" + urllib.parse.urlencode(params)
    res = json.loads(http_get(url))
    if "error" in res:
        raise RuntimeError(f"ArcGIS error {res['error']} for {layer}")
    feats = [f["attributes"] for f in res.get("features", [])]
    cache.put("arcgis", key, feats)
    return feats


def grid_lookup(cache: Cache, lat: float, lon: float) -> dict:
    cap = arcgis_point(cache, LAYER_CAPACITY, lat, lon)
    if cap:
        a = cap[0]
        return {"grid_owner": "Vattenfall Eldistribution", "substation": a.get("Stationsnamn"),
                "spare_mw_high_consumption": a.get("Elkonsumtion_hög__MW_"),
                "spare_mw_text": a.get("Elkonsumtion_hög__text_"),
                "years_to_connection": a.get("Antal_år_till_möjlig_anslutning"),
                "grid_note": "Vattenfall capacity map, indicative"}
    if arcgis_point(cache, LAYER_NO_INFO, lat, lon):
        return {"grid_owner": "Vattenfall Eldistribution", "grid_note": "Vattenfall area without published capacity"}
    conc = arcgis_point(cache, LAYER_CONCESSIONS, lat, lon)
    if conc:
        return {"grid_owner": conc[0].get("FöretagNa"), "grid_note": "no published capacity, ask the grid company"}
    return {"grid_note": "grid owner unknown (outside Vattenfall's layers)"}


# --- output ----------------------------------------------------------------------
def write_outputs(rows: list[dict], out_dir: Path, stem: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    jp, cp = out_dir / f"{stem}.jsonl", out_dir / f"{stem}.csv"
    with open(jp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps({k: r.get(k) for k in FIELDS}, ensure_ascii=False) + "\n")
    with open(cp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        for r in rows:
            vals = []
            for k in FIELDS:
                v = r.get(k)
                vals.append(" | ".join(v) if isinstance(v, list) else "" if v is None else v)
            w.writerow(vals)
    return jp, cp


ENERGYADS_SOURCE = "bolagsverket-konkurs"
ENERGYADS_FIELDS = [
    "url", "text", "source", "source_id", "address", "city", "area_name", "lat", "lon", "geo_precision",
    "locale_types", "size_min_m2", "size_max_m2", "deal_type", "published_on", "landlord", "summary", "note",
]
EVENT_LABEL = {
    "BANKRUPTCY_DECLARED": "Bankruptcy declared", "LIQUIDATION_STARTED": "Liquidation started",
    "DEREGISTERED_AFTER_BANKRUPTCY": "Deregistered after bankruptcy",
    "DEREGISTERED_AFTER_LIQUIDATION": "Deregistered after liquidation",
}


def energyads_listing(r: dict) -> dict:
    """One located company as an EnergyAds listing row (see app/power/ingest.py there).

    Grid capacity goes in `note`, not `text`: EnergyAds classifies `text` for power the
    site itself offers, and a substation's spare capacity is not that.
    """
    facts = [f"{EVENT_LABEL.get(r['event_type'], r['event_type'])} {r['event_date']}: "
             f"{r['name']} ({r['org_number_formatted']})"]
    if r.get("buildings_land_sek"):
        facts.append(f"owned buildings/land {r['buildings_land_sek'] / 1e6:.1f} MSEK")
    if r.get("machinery_sek"):
        facts.append(f"machinery {r['machinery_sek'] / 1e6:.1f} MSEK")
    if r.get("employees"):
        facts.append(f"{r['employees']:.0f} employees")
    if r.get("sni_group"):
        facts.append(f"industry {r['sni_group']} (SNI {r['sni_code']})")
    if r.get("report_period_end"):
        facts.append(f"annual report {r['report_period_end']}")
    if r.get("spare_mw_text"):
        grid = (f"Vattenfall substation {r['substation']}: {r['spare_mw_text']} MW spare for high consumption, "
                f"{r['years_to_connection']} years to connection (indicative)")
    else:
        grid = ", ".join(x for x in (r.get("grid_owner"), r.get("grid_note")) if x)
    return {
        "url": f"konkurs:{r['org_number']}",  # not http: EnergyAds shows it as sheet data, without a link
        "text": r.get("business_text") or "",
        "source": ENERGYADS_SOURCE,
        "source_id": r["org_number"],
        "address": r.get("address") or "",
        "city": r.get("city") or "",
        "area_name": r.get("city") or "",
        "lat": r.get("lat"),
        "lon": r.get("lon"),
        "geo_precision": r.get("geo_precision") or "",
        "locale_types": "; ".join(r.get("property_types") or []),
        "size_min_m2": "",
        "size_max_m2": "",
        "deal_type": "unknown",
        "published_on": r["event_date"],
        "landlord": "",
        "summary": "; ".join(facts),
        "note": (f"Footprint {r['footprint_class']} ({r['footprint_score']} points). Grid: {grid or 'unknown'}. "
                 f"Address: {r.get('address_source')}."),
    }


def write_energyads(rows: list[dict], out_dir: Path, stem: str) -> tuple[Path, int]:
    path = out_dir / f"{stem}.csv"
    located = [r for r in rows if r.get("lat") is not None]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=ENERGYADS_FIELDS)
        w.writeheader()
        for r in located:
            w.writerow({k: ("" if v is None else v) for k, v in energyads_listing(r).items()})
    return path, len(located)


# --- main --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Estimate footprint, site and grid capacity of bankrupt companies.")
    ap.add_argument("--events", type=Path, required=True, help="konkurs_events_<date>.jsonl from konkurs_watch.py")
    ap.add_argument("--scb-file", type=Path, default=Path("data/scb_bulkfil.zip"))
    ap.add_argument("--index-db", type=Path, default=Path("data/arsred_index.db"))
    ap.add_argument("--cache-db", type=Path, default=Path("data/lookup_cache.db"))
    ap.add_argument("--index-from", type=int, default=2024, help="first year of annual report batches to index")
    ap.add_argument("--min-class", choices=["small", "medium", "large"], default="medium",
                    help="geocode and grid-check companies with at least this footprint (default medium)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out-dir", type=Path, default=Path("out"))
    args = ap.parse_args()

    events = [json.loads(line) for line in open(args.events, encoding="utf-8")]
    by_org: dict[str, dict] = {}
    for e in events:  # keep one row per company, bankruptcy before liquidation
        prev = by_org.get(e["org_number"])
        if prev is None or (e["event_type"].startswith("BANKRUPTCY") and not prev["event_type"].startswith("BANKRUPTCY")):
            by_org[e["org_number"]] = e
    print(f"{len(by_org)} companies in {args.events.name}", file=sys.stderr)

    if not args.scb_file.exists():
        print(f"Downloading SCB file to {args.scb_file} ...", file=sys.stderr)
        args.scb_file.parent.mkdir(parents=True, exist_ok=True)
        args.scb_file.write_bytes(http_get(SCB_URL, timeout=600))
    scb = load_scb(args.scb_file, set(by_org))
    print(f"SCB: matched {len(scb)}", file=sys.stderr)

    args.index_db.parent.mkdir(parents=True, exist_ok=True)
    idx = open_index(args.index_db)
    update_index(idx, args.index_from, date.today(), args.workers)
    cache = Cache(args.cache_db)

    rows = []
    for orgnr, e in by_org.items():
        s = scb.get(orgnr) or {}
        sni = (s.get("Ng1") or "").strip()
        rows.append({
            "org_number": orgnr, "org_number_formatted": e["org_number_formatted"], "name": e["name"],
            "event_type": e["event_type"], "event_date": e["event_date"], "address_raw": e.get("address_raw"),
            "sni_code": sni if sni and sni != "00000" else None,
            "sni_group": SPACE_INTENSIVE_SNI.get(sni[:2]) if sni else None,
        })

    found = [(r, latest_report(idx, r["org_number"])) for r in rows]
    found = [(r, rep) for r, rep in found if rep]
    print(f"Annual reports: found for {len(found)} of {len(rows)} companies, fetching ...", file=sys.stderr)

    def get(item):
        r, (period_end, url, member) = item
        key = f"{url}|{member}"
        rec = cache.get("report", key)
        if rec is None:
            try:
                rec = fetch_report(url, member, period_end)
            except Exception as ex:  # one broken report should not stop the run
                print(f"  report failed {r['org_number']}: {ex}", file=sys.stderr)
                return
            cache.put("report", key, rec)
        r.update(rec)

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(get, found))

    for r in rows:
        words = sorted({w.lower() for w in SPACE_WORDS.findall(r.get("business_text") or "")})
        r["space_keywords"] = ", ".join(words) or None
        if r.get("business_text") and len(r["business_text"]) > 400:
            r["business_text"] = r["business_text"][:400] + "..."
        r["footprint_score"], r["footprint_class"], r["footprint_reasons"] = score_footprint(r)
        r["property_types"] = SNI_PROPERTY_TYPES.get(r.get("sni_group") or "", [])

    geo = Geocoder(cache)
    shortlist = [r for r in rows if CLASS_ORDER[r["footprint_class"]] >= CLASS_ORDER[args.min_class]]
    print(f"Locating {len(shortlist)} companies with footprint >= {args.min_class} "
          f"(Nominatim, ~1 s each when not cached) ...", file=sys.stderr)
    for i, r in enumerate(shortlist, 1):
        r.update(pick_site(scb.get(r["org_number"]), r.get("address_raw"), r.get("report_signed_in")))
        hit, level = geo.locate(r)
        if hit:
            r["lat"], r["lon"], r["geo_precision"] = round(hit["lat"], 6), round(hit["lon"], 6), level
            try:
                r.update(grid_lookup(cache, hit["lat"], hit["lon"]))
            except Exception as ex:
                r["grid_note"] = f"grid lookup failed: {ex}"
        if i % 25 == 0:
            print(f"  {i}/{len(shortlist)}", file=sys.stderr)

    rows.sort(key=lambda r: (-r["footprint_score"], -(r.get("spare_mw_high_consumption") or -1), r["name"]))
    stem = "sites_" + args.events.stem.replace("konkurs_events_", "")
    jp, cp = write_outputs(rows, args.out_dir, stem)
    ep, n_located = write_energyads(rows, args.out_dir, stem.replace("sites_", "energyads_", 1))

    from collections import Counter
    print("\nFootprint classes: " + ", ".join(f"{k} {v}" for k, v in Counter(r["footprint_class"] for r in rows).most_common()),
          file=sys.stderr)
    for r in rows[:15]:
        mw = r.get("spare_mw_text")
        grid = f"{r.get('substation')} {mw} MW spare" if mw else (r.get("grid_owner") or r.get("grid_note") or "")
        print(f"  {r['footprint_score']:>2} {r['footprint_class']:<6} {r['name'][:38]:<38} "
              f"{(r.get('city') or '')[:14]:<14} {grid}", file=sys.stderr)
    print(f"\nWrote {jp}\nWrote {cp}\nWrote {ep} ({n_located} located sites, EnergyAds listing format)",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
