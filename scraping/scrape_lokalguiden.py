#!/usr/bin/env python3
"""
Scrape Lokalguiden.se premises, optionally isolated to a region.

Coordinates, area and text are embedded in each listing page
(`var singlePremises = {...}`), so no geocoding is needed.

--region NAME uses the site's own search pages for that place (city, county
or landscape, e.g. Göteborg, Stockholm, Götaland) to find the listings first,
so only those pages are downloaded. These pages cover available (to let)
premises.

Run directly to write its own CSV, or via scrape_all.py for one combined CSV.
Usage: python scrape_lokalguiden.py --region Göteborg --out lokalguiden.json
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote, unquote

from common import Polite, clean, fold, keep_listing, load_cache, run_single, save_cache, sitemap_urls

SITEMAP = "https://www.lokalguiden.se/sitemap.xml"
CACHE_NAME = "lokalguiden.json"
# Free-text fields of the listing that are scanned for keywords.
TEXT_FIELDS = [
    "description", "shortDescription", "floorPlan", "surroundings", "other",
    "heating", "signAbility", "rentInformation", "includedInRent", "parking",
    "communication", "directions",
]


def parse(html: str, url: str) -> dict | None:
    m = re.search(r"var\s+singlePremises\s*=\s*", html)
    if not m:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except json.JSONDecodeError:
        return None
    loc = data.get("location") or {}
    try:
        lat, lon = float(loc["latitude"]), float(loc["longitude"])
    except (KeyError, TypeError, ValueError):
        lat = lon = None
    area = data.get("area") or {}
    return {
        "source": "lokalguiden",
        "url": url,
        "id": data.get("id"),
        "address": data.get("address"),
        "city": (data.get("city") or {}).get("name"),
        "locale_types": "; ".join(t.get("name", "") for t in data.get("types", [])),
        "size_min_m2": area.get("min"),
        "size_max_m2": area.get("max"),
        "lat": lat,
        "lon": lon,
        "text": clean(" ".join(
            str(data[k]) for k in TEXT_FIELDS if isinstance(data.get(k), str)
        )),
    }


SEARCH_MARKER = "/lediga-lokaler/"


def _ssr_matches(html: str) -> dict | None:
    m = re.search(r"var\s+backendSsrMatches\s*=\s*", html)
    if not m:
        return None
    try:
        return json.JSONDecoder().raw_decode(html[m.end():])[0]
    except json.JSONDecodeError:
        return None


def resolve_regions(all_urls: list[str], regions: list[str]) -> list[str]:
    """Map user-given names to Lokalguiden search-page URLs (all premises types)."""
    searches = {}
    for u in all_urls:
        if SEARCH_MARKER in u:
            slug = unquote(u.split(SEARCH_MARKER, 1)[1])
            if slug:
                searches[fold(slug)] = (slug, u)
    found = []
    for name in regions:
        hit = searches.get(fold(name))
        if hit:
            found.append(hit[1])
            continue
        near = sorted({s for k, (s, _) in searches.items() if fold(name) in k})[:15]
        raise SystemExit(
            f"Lokalguiden has no region called '{name}'."
            + (f" Closest matches: {', '.join(near)}" if near else " Try a city or county name, e.g. Göteborg.")
        )
    return found


def listing_urls_for_region(site: Polite, search_url: str) -> list[str]:
    """Walk the paginated search results of one region and collect listing URLs."""
    out, offset, total = [], 0, None
    page = 1
    while total is None or offset < total:
        html = site.get(search_url if page == 1 else f"{search_url}?page={page}")
        data = _ssr_matches(html) if html else None
        if not data:
            break
        total = data.get("total", 0)
        ads = (data.get("ads") or []) + (data.get("sponsored") or [])
        for ad in ads:
            if ad.get("slug"):
                out.append("https://www.lokalguiden.se/lokal/" + quote(ad["slug"]))
        if not data.get("ads"):
            break
        offset += data.get("limit") or len(data["ads"])
        page += 1
    return list(dict.fromkeys(out))


def scrape(bbox, limit: int | None, regions: list[str] | None = None) -> list[dict]:
    site = Polite("https://www.lokalguiden.se")
    all_urls = sitemap_urls(SITEMAP)
    if regions:
        urls = []
        for search_url in resolve_regions(all_urls, regions):
            found = listing_urls_for_region(site, search_url)
            print(f"Lokalguiden: {len(found)} listings in region {unquote(search_url.split(SEARCH_MARKER)[1])}")
            urls += found
        urls = list(dict.fromkeys(urls))
    else:
        urls = [u for u in all_urls if "/lokal/" in u]
        print(f"Lokalguiden: {len(urls)} listings in sitemap")
    cache = load_cache(CACHE_NAME)  # url -> parsed record or None
    results, fetched = [], 0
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
                print(f"  {i}/{len(urls)}")
        if keep_listing(rec, bbox):
            results.append(rec)
    save_cache(CACHE_NAME, cache)
    return results


if __name__ == "__main__":
    run_single(scrape, __doc__, "lokalguiden.json")
