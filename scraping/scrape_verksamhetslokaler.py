#!/usr/bin/env python3
"""
Scrape Verksamhetslokaler.se premises, optionally isolated to a region.

--region NAME: the sitemap only gives an area slug per ad, so one ad per area
is fetched once (cached) to learn its city. Only ads in areas whose city or
area name matches NAME are then downloaded and geocoded.

Size and text come from the page's JSON-LD. The pages have no coordinates, so
the street address is geocoded with OpenStreetMap Nominatim (cached, max 1
request/second). If the street is not found it falls back to the area name
(geo_precision = "area").

Nominatim requires an identifying User-Agent, so the runner needs --contact.

Run directly to write its own CSV, or via scrape_all.py for one combined CSV.
Usage: python scrape_verksamhetslokaler.py --contact you@yourmail.com --region Göteborg --out verksamhetslokaler.json
"""
from __future__ import annotations

import json
import re
import time

import requests

from common import (
    TIMEOUT, Polite, clean, fold, keep_listing, load_cache, run_single, save_cache,
    session, sitemap_urls,
)

SITEMAP = "https://www.verksamhetslokaler.se/sitemapads.xml"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
NOMINATIM_DELAY_S = 1.1  # Nominatim policy: max 1 req/s
CACHE_NAME = "verksamhetslokaler.json"
GEO_CACHE_NAME = "nominatim.json"


def geocode(query: str, geo_cache: dict, last=[0.0]) -> tuple[float, float] | None:
    if query in geo_cache:
        v = geo_cache[query]
        return tuple(v) if v else None
    wait = NOMINATIM_DELAY_S - (time.time() - last[0])
    if wait > 0:
        time.sleep(wait)
    last[0] = time.time()
    try:
        r = session.get(
            NOMINATIM,
            params={"q": query, "format": "jsonv2", "countrycodes": "se", "limit": 1},
            timeout=TIMEOUT,
        )
        if r.status_code in (403, 429):
            raise SystemExit(
                f"Nominatim returned {r.status_code}. Its usage policy requires a valid, "
                "identifying User-Agent: run with --contact your@email.com (and keep to 1 req/s)."
            )
        r.raise_for_status()
        hits = r.json()
    except (requests.RequestException, ValueError):
        return None  # transient: do not cache
    geo_cache[query] = [float(hits[0]["lat"]), float(hits[0]["lon"])] if hits else None
    return tuple(geo_cache[query]) if geo_cache[query] else None


def parse(html: str, url: str) -> dict | None:
    listing = place = None
    for m in re.finditer(r'ld\+json">(.*?)</script>', html, re.S):
        try:
            doc = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        for node in doc.get("@graph", []) if isinstance(doc, dict) else []:
            t = node.get("@type")
            types = t if isinstance(t, list) else [t]
            if "RealEstateListing" in types:
                listing = node
            elif t == "Place":
                place = node
    if not listing or not place:
        return None

    all_props = place.get("additionalProperty", [])
    props = {p.get("name"): p for p in all_props}
    # A listing can have several premises types; keep them all.
    locale_types = []
    for p in all_props:
        if p.get("name") == "Commercial premises type":
            for v in re.split(r"[,;/]", str(p.get("value", ""))):
                v = v.strip()
                if v and v not in locale_types:
                    locale_types.append(v)

    def num(name):
        try:
            return float(props[name]["value"])
        except (KeyError, TypeError, ValueError):
            return None

    # name looks like "Kontor att hyra, Malmö Centrum, Östra Rönneholmsvägen"
    parts = [p.strip() for p in listing.get("name", "").split(",")]
    addr = place.get("address", {})
    return {
        "source": "verksamhetslokaler",
        "url": url,
        "id": (listing.get("identifier") or {}).get("value"),
        "address": parts[-1] if len(parts) >= 3 else "",
        "city": addr.get("addressRegion"),
        "area_name": addr.get("addressLocality"),
        "locale_types": "; ".join(locale_types),
        "size_min_m2": num("Size"),
        "size_max_m2": num("Maximum size") or num("Total size"),
        "lat": None,
        "lon": None,
        "text": clean(" ".join(filter(None, [listing.get("abstract"), listing.get("description")]))),
    }


def area_slug(url: str) -> str:
    """'.../hyra/kontorslokaler/malmoe-centrum/65047' -> 'malmoe-centrum'"""
    parts = url.split("/")
    return parts[5] if len(parts) > 6 else ""


def matches_region(rec: dict, wanted: list[str]) -> bool:
    city, area = fold(rec.get("city")), fold(rec.get("area_name"))
    for w in wanted:
        if w == city or w == area or re.search(rf"\b{re.escape(w)}\b", area):
            return True
    return False


def resolve_area_slugs(urls, wanted, site, cache, limit_state) -> set[str]:
    """
    The sitemap only tells us an area slug per ad ('malmoe-centrum'). Fetch one
    ad per slug (cached) to learn its city, and keep the slugs inside the region.
    """
    by_slug: dict[str, list[str]] = {}
    for u in urls:
        by_slug.setdefault(area_slug(u), []).append(u)
    print(f"Verksamhetslokaler: resolving {len(by_slug)} areas to find those in the region")
    keep = set()
    for slug, members in by_slug.items():
        rec = next((cache[u] for u in members if cache.get(u)), None)
        if rec is None:
            u = members[0]
            if limit_state["limit"] is not None and limit_state["fetched"] >= limit_state["limit"]:
                break
            html = site.get(u)
            limit_state["fetched"] += 1
            rec = parse(html, u) if html else None
            if html is not None:
                cache[u] = rec
        if rec and matches_region(rec, wanted):
            keep.add(slug)
    save_cache(CACHE_NAME, cache)
    return keep


def scrape(bbox, limit: int | None, regions: list[str] | None = None) -> list[dict]:
    site = Polite("https://www.verksamhetslokaler.se")
    urls = sitemap_urls(SITEMAP)
    print(f"Verksamhetslokaler: {len(urls)} listings in sitemap")
    cache = load_cache(CACHE_NAME)
    geo_cache = load_cache(GEO_CACHE_NAME)
    wanted = [fold(r) for r in regions or []]
    state = {"fetched": 0, "limit": limit}
    if wanted:
        keep = resolve_area_slugs(urls, wanted, site, cache, state)
        urls = [u for u in urls if area_slug(u) in keep]
        print(f"Verksamhetslokaler: {len(urls)} listings in the selected region")
    results = []
    fetched = state["fetched"]
    for i, url in enumerate(urls, 1):
        if url in cache:
            rec = cache[url]
        else:
            if limit is not None and fetched >= limit:
                break
            html = site.get(url)
            fetched += 1
            rec = parse(html, url) if html else None
            if html is not None:
                cache[url] = rec
            if fetched % 25 == 0:
                save_cache(CACHE_NAME, cache)
                save_cache(GEO_CACHE_NAME, geo_cache)
                print(f"  {i}/{len(urls)}")
        if rec and rec["lat"] is None:
            # Geocode outside the page cache so failed lookups are retried next run.
            queries = []
            if rec["address"]:
                queries.append((f'{rec["address"]}, {rec["area_name"]}, {rec["city"]}, Sverige', "address"))
            queries.append((f'{rec["area_name"]}, {rec["city"]}, Sverige', "area"))
            for q, precision in queries:
                pos = geocode(q, geo_cache)
                if pos:
                    rec["lat"], rec["lon"], rec["geo_precision"] = pos[0], pos[1], precision
                    break
        if keep_listing(rec, bbox) and (not wanted or matches_region(rec, wanted)):
            results.append(rec)
    save_cache(CACHE_NAME, cache)
    save_cache(GEO_CACHE_NAME, geo_cache)
    return results



if __name__ == "__main__":
    run_single(scrape, __doc__, "verksamhetslokaler.json", require_contact=True)
