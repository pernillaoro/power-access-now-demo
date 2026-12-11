"""Shared helpers for the Lokalguiden and Verksamhetslokaler scrapers."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import unicodedata
import time
import urllib.robotparser
import xml.etree.ElementTree as ET
from pathlib import Path

import requests


# A trailing * means "any word starting with this stem". Without it the word
# must match exactly. Matching is case-insensitive.
KEYWORDS = [
    "el", "elektr*", "ström", "strömförsörjning", "elförbrukning",
    "elanslutning", "elavtal", "elmätare", "elcentral", "elskåp", "elpanel",
    "elstolpe", "elinstallation", "elkraft", "elbil*", "elfordon",
    "laddbox*", "laddstation*", "laddstolpe*", "laddplats*", "laddinfrastruktur",
    "3-fas", "trefas", "400v", "230v", "380v",
    "säkring*", "huvudsäkring*", "abonnemang", "effekt", "effektuttag",
    "kw", "kva", "kwh", "mw", "mwh",
    "transformator*", "transformatorstation", "nätstation", "ställverk",
    "högspänning", "lågspänning", "starkström",
    "solcell*", "solpanel*", "solenergi", "batterilager", "reservkraft",
    "generator", "ups", "serverhall", "datahall", "kyla", "kylmaskin*",
    "värmepump*", "belysning", "led-belysning",
]

USER_AGENT = "natkollen-research-scraper/1.0 (contact: you@example.com)"
DELAY_S = 1.5  # delay between page requests per site
TIMEOUT = 30
CACHE_DIR = Path(".cache_lokaler")

session = requests.Session()
session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "sv-SE,sv;q=0.9"})


class Polite:
    """Rate limiter + robots.txt check for one host."""

    def __init__(self, base: str, delay: float = DELAY_S):
        self.delay = delay
        self.last = 0.0
        self.robots = urllib.robotparser.RobotFileParser()
        # Fetch with our own UA (urllib's default UA gets 403 on some hosts,
        # which the parser would treat as "everything disallowed").
        try:
            r = session.get(base + "/robots.txt", timeout=TIMEOUT)
            self.robots.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            self.robots.parse([])

    def get(self, url: str) -> str | None:
        if not self.robots.can_fetch(USER_AGENT, url):
            print(f"  robots.txt disallows {url}", file=sys.stderr)
            return None
        wait = self.delay - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        try:
            r = session.get(url, timeout=TIMEOUT)
        except requests.RequestException as e:
            print(f"  request failed {url}: {e}", file=sys.stderr)
            return None
        if r.status_code != 200:
            print(f"  HTTP {r.status_code} {url}", file=sys.stderr)
            return None
        r.encoding = r.encoding or "utf-8"
        return r.text


def sitemap_urls(url: str) -> list[str]:
    r = session.get(url, timeout=TIMEOUT)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    return [e.text.strip() for e in root.iter() if e.tag.endswith("}loc") and e.text]


def _build_keyword_regex(keywords: list[str]) -> re.Pattern:
    parts = []
    for kw in sorted(set(keywords), key=len, reverse=True):
        parts.append(re.escape(kw[:-1]) + r"\w*" if kw.endswith("*") else re.escape(kw))
    return re.compile(r"(?<!\w)(" + "|".join(parts) + r")(?!\w)", re.IGNORECASE)


KW_RE = _build_keyword_regex(KEYWORDS)


def find_keywords(text: str) -> list[str]:
    return sorted({m.group(1).lower() for m in KW_RE.finditer(text)})


def in_bbox(lat: float, lon: float, bbox) -> bool:
    s, w, n, e = bbox
    return s <= lat <= n and w <= lon <= e


def keep_listing(rec: dict | None, bbox) -> bool:
    """No bbox: keep everything. With a bbox the listing needs coordinates inside it."""
    if not rec:
        return False
    if bbox is None:
        return True
    return rec.get("lat") is not None and in_bbox(rec["lat"], rec["lon"], bbox)


def fold(s: str | None) -> str:
    """Lower-case, accent-free, punctuation-free form for name matching ('Göteborg' == 'goteborg')."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def strings_in(obj, skip_keys=("image", "images", "url", "slug", "logo")) -> list[str]:
    """All human text inside a JSON structure."""
    out = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k not in skip_keys:
                out.extend(strings_in(v, skip_keys))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(strings_in(v, skip_keys))
    return out


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def load_cache(name: str) -> dict:
    CACHE_DIR.mkdir(exist_ok=True)
    p = CACHE_DIR / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_cache(name: str, data: dict) -> None:
    CACHE_DIR.mkdir(exist_ok=True)
    (CACHE_DIR / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


FIELDS = [
    "source", "listing_count", "id", "url", "address", "city", "locale_types",
    "size_m2", "size_min_m2", "size_max_m2", "lat", "lon", "geo_precision",
    "electricity_keywords", "keyword_count",
]

# --------------------------------------------------------------------------
# Overlap detection
# --------------------------------------------------------------------------
MERGE_RADIUS_M = 25.0


def _norm(s: str | None) -> str:
    s = re.sub(r"[^\w\s]", " ", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def _street_name(address: str | None) -> str:
    """Normalized address without house numbers, e.g. 'Kungsgatan 10B' -> 'kungsgatan'."""
    return re.sub(r"\b\d+\s*[a-zåäö]?\b", " ", _norm(address)).strip()


def _has_number(address: str | None) -> bool:
    return bool(re.search(r"\d", address or ""))


def _dist_m(a: dict, b: dict) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def _is_same_prospect(a: dict, b: dict, radius_m: float) -> bool:
    if _norm(a.get("city")) != _norm(b.get("city")):
        return False
    # Same street address including house number.
    if (_has_number(a.get("address")) and _has_number(b.get("address"))
            and _norm(a["address"]) == _norm(b["address"])):
        return True
    # Same street name and practically the same spot (covers listings whose
    # address lacks a house number and were geocoded to the street).
    sa, sb = _street_name(a.get("address")), _street_name(b.get("address"))
    if sa and sa == sb and a.get("lat") is not None and b.get("lat") is not None:
        return _dist_m(a, b) <= radius_m
    return False


def _join(values) -> str:
    seen = []
    for v in values:
        for part in str(v).split(";"):
            part = part.strip()
            if part and part not in seen:
                seen.append(part)
    return "; ".join(seen)


def merge_group(group: list[dict]) -> dict:
    if len(group) == 1:
        out = dict(group[0])
        out["listing_count"] = 1
        return out
    # Best coordinates: exact (no geo_precision, i.e. from the site) before address, before area.
    rank = {None: 0, "address": 1, "area": 2}
    best = min(group, key=lambda r: (r.get("lat") is None, rank.get(r.get("geo_precision"), 3)))
    same_precision = [r for r in group
                      if r.get("lat") is not None and r.get("geo_precision") == best.get("geo_precision")]
    mins = [r["size_min_m2"] for r in group if r.get("size_min_m2") is not None]
    maxs = [r["size_max_m2"] for r in group if r.get("size_max_m2") is not None]
    return {
        "source": _join(r["source"] for r in group),
        "listing_count": len(group),
        "id": _join(r.get("id", "") for r in group),
        "url": _join(r["url"] for r in group),
        "address": max(((r.get("address") or "").strip() for r in group), key=lambda a: (_has_number(a), len(a))),
        "city": best.get("city"),
        "locale_types": _join(r.get("locale_types", "") for r in group),
        # Range across listings; sizes are not summed because the same space
        # is often advertised more than once.
        "size_min_m2": min(mins) if mins else None,
        "size_max_m2": max(maxs) if maxs else None,
        "lat": sum(r["lat"] for r in same_precision) / len(same_precision) if same_precision else None,
        "lon": sum(r["lon"] for r in same_precision) / len(same_precision) if same_precision else None,
        "geo_precision": best.get("geo_precision"),
        "text": " ".join(r["text"] for r in group),
    }


def merge_duplicates(records: list[dict], radius_m: float = MERGE_RADIUS_M) -> list[dict]:
    """Collapse listings of the same prospect (same address, or same street within radius_m) into one row."""
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    # Candidates share a city; compare within a city only.
    by_city: dict[str, list[int]] = {}
    for i, r in enumerate(records):
        by_city.setdefault(_norm(r.get("city")), []).append(i)
    for idxs in by_city.values():
        # Bucket by street name so we compare few pairs.
        by_street: dict[str, list[int]] = {}
        for i in idxs:
            by_street.setdefault(_street_name(records[i].get("address")), []).append(i)
        for members in by_street.values():
            for x in range(len(members)):
                for y in range(x + 1, len(members)):
                    if _is_same_prospect(records[members[x]], records[members[y]], radius_m):
                        union(members[x], members[y])

    groups: dict[int, list[dict]] = {}
    for i, r in enumerate(records):
        groups.setdefault(find(i), []).append(r)
    return [merge_group(g) for g in groups.values()]


def _fmt(n) -> str:
    return "" if n is None else f"{n:g}"


def size_label(rec: dict) -> str:
    lo, hi = rec.get("size_min_m2"), rec.get("size_max_m2")
    if lo is None and hi is None:
        return ""
    if lo is None or hi is None or lo == hi:
        return _fmt(hi if lo is None else lo)
    return f"{_fmt(lo)}-{_fmt(hi)}"


def make_arg_parser(doc: str, default_out: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", nargs="+", metavar="NAME",
                    help="Only fetch listings in these places, e.g. --region Göteborg Mölndal. "
                         "Names are matched without regard to case or accents. Unlike --bbox this "
                         "limits what is downloaded, so runs are much shorter.")
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("S", "W", "N", "E"), default=None,
                    help="Optional extra filter on the result: south west north east, WGS84 degrees. "
                         "Does not reduce downloads; combine with --region.")
    ap.add_argument("--out", default=default_out,
                    help="JSON file, one prospect per entry: [link, [lat, lon], size_m2, [keywords]]")
    ap.add_argument("--csv", metavar="FILE",
                    help="Also write a detailed table (url, address, types, size range, ...) to this CSV")
    ap.add_argument("--limit", type=int, default=None,
                    help="Max NEW pages to fetch this run (cached pages are free). Good for testing.")
    ap.add_argument("--only-with-keywords", action="store_true",
                    help="Only output listings that mention at least one keyword")
    ap.add_argument("--contact", help="Your email/URL, added to the User-Agent")
    ap.add_argument("--no-merge", action="store_true",
                    help="Keep every listing as its own row instead of merging duplicates")
    ap.add_argument("--merge-radius", type=float, default=MERGE_RADIUS_M, metavar="METRES",
                    help="Same street name within this distance counts as the same prospect (default 25)")
    return ap


def apply_contact(args) -> None:
    if args.contact:
        session.headers["User-Agent"] = f"natkollen-research-scraper/1.0 ({args.contact})"


def warn_if_unbounded(args) -> None:
    if not args.region and not args.bbox and args.limit is None:
        print("Note: no --region or --bbox given, so every listing in Sweden will be fetched "
              "(many hours). Use --region <name> to isolate an area.", file=sys.stderr)


def run_single(scrape_fn, doc: str, default_out: str, require_contact: bool = False) -> None:
    """Entry point for running one site script on its own: scrape and write its own CSV."""
    ap = make_arg_parser(doc, default_out)
    args = ap.parse_args()
    if require_contact and not args.contact:
        ap.error("--contact is required (Nominatim needs an identifying User-Agent)")
    apply_contact(args)
    warn_if_unbounded(args)
    write_output(scrape_fn(args.bbox, args.limit, args.region), args)


def to_prospect(rec: dict) -> list:
    """
    Storage format of one prospect:
        ["website link", [lat, lon], size_m2, ["keyword", ...]]
    The link is the listing URL (the first one when several listings were
    merged; all of them are in the --csv table). lat/lon is null when the listing has no coordinates. size_m2 is an int: the
    largest size advertised for the prospect (null when unknown).
    """
    location = [rec["lat"], rec["lon"]] if rec.get("lat") is not None else None
    size = rec.get("size_max_m2")
    if size is None:
        size = rec.get("size_min_m2")
    link = (rec.get("url") or "").split(";")[0].strip()  # merged prospects: first listing
    return [link, location, None if size is None else int(round(size)), find_keywords(rec["text"])]


def dump_prospects(prospects: list[list]) -> str:
    """JSON array with one prospect per line."""
    return "[\n" + ",\n".join(json.dumps(p, ensure_ascii=False) for p in prospects) + "\n]\n"


def write_output(records: list[dict], args) -> None:
    before = len(records)
    if not args.no_merge:
        records = merge_duplicates(records, args.merge_radius)
        print(f"Merged {before} listings into {len(records)} prospects")
    else:
        for r in records:
            r["listing_count"] = 1
    for r in records:
        kws = find_keywords(r["text"])
        r["electricity_keywords"] = ";".join(kws)
        r["keyword_count"] = len(kws)
        r["size_m2"] = size_label(r)
    if args.only_with_keywords:
        records = [r for r in records if r["keyword_count"]]
    records.sort(key=lambda r: -r["keyword_count"])

    prospects = [to_prospect(r) for r in records]
    Path(args.out).write_text(dump_prospects(prospects), encoding="utf-8")
    print(f"Wrote {len(prospects)} prospects to {args.out}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(records)
        print(f"Wrote detailed table to {args.csv}")
