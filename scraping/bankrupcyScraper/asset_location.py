"""
asset_location.py - find where a bankrupt company's property (the asset) is, and use
that as the location. When no asset address is found, use the company's address.

Asset evidence, best first
    1. A street address in the annual report next to property words, e.g.
       "moderbolag åt Fastighets AB Grossistgatan 7" or "lokaler på Industrigatan 5".
    2. A street address in the company name, e.g. "Bostadsrättsföreningen Sanatoriegatan 18".
    3. A property designation, from the report ("fastigheten Rävsta 5:113") or the
       company name ("Aktiebolaget Bjurliden 1", "Alingsås Hammaren 2&6 AB"). It is
       located through OpenStreetMap's block or place name in the company's town.
    4. A town in the company name ("Ski Lodge centrum i Funäsdalen AB", "Jönköping Hotel
       Apartments AB"), used only when the company address is a law firm/box address,
       cannot be located, or lies more than MAX_PLACE_KM away.
Company address fallback
    5. SCB / Bolagsverket street address that is not a law firm, accountant or box.
    6. The registered address as it is (often the trustee's law firm), so every company
       gets a location. address_source says so.

Every result is in EnergyAds' site notation: address, city, postal_code, lat, lon,
geo_precision ('address' = street address with number, 'street' = street only,
'area' = block, place, postcode or town), plus location_type ('asset' or
'company address'), address_source and asset_evidence (the text it came from).
"""
from __future__ import annotations

import math
import re
from typing import Optional

from site_footprint import LAWYERISH, Cache, Geocoder, km_between, latest_report, pick_site, read_report_xhtml, \
    report_plain_text

STREET_SUFFIX = (r"(?:gatan|vägen|gränd(?:en)?|torget|backen|stigen|leden|allén|stråket|kajen|esplanaden|"
                 r"promenaden|slingan|ringen|plan|platsen|gata|väg)")
STREET_RE = re.compile(
    r"\b((?:(?:Östra|Västra|Norra|Södra|Gamla|Stora|Lilla|Nya|Övre|Nedre)\s)?[A-ZÅÄÖ][a-zåäöé]*" + STREET_SUFFIX +
    r"|(?:[A-ZÅÄÖ][a-zåäöé]+\s){1,2}(?:[Vv]äg|[Gg]ata))"
    r"\s+(\d{1,4}(?:\s?[A-H])?)\b"
)
# 'Rävsta 5:113', 'Gislaved Bobus 1:23'; block numbers are short, so 'BFNAR 2016:10' never matches
DESIGNATION_RE = re.compile(r"\b((?:[A-ZÅÄÖ][a-zåäöé-]+\s)?[A-ZÅÄÖ][a-zåäöé-]+)\s(\d{1,3}:\d{1,4})\b")
PROPERTY_CONTEXT = re.compile(r"fastighet|lokal|byggnad|belägen|adress|hyr|förvärv|äger|tomt|anläggning", re.I)
NOT_ASSET_CONTEXT = re.compile(r"advokat|revisor|revision|redovisningsbyrå|c/o|box\s*\d", re.I)
COMPANY_WORDS = re.compile(
    r"\b(?:aktiebolaget|aktiebolag|ab|fastighets(?:aktiebolaget|bolaget|ab)?|fastigheter|bostadsrättsförening(?:en)?|"
    r"brf|handelsbolag(?:et)?|hb|kommanditbolag(?:et)?|kb|ekonomisk förening|i likvidation)\b",
    re.I,
)
# what remains of a company name after removing company words: '[Town] Block 2[&6]'
NAME_BLOCK_RE = re.compile(r"^(?:([A-ZÅÄÖ][a-zåäö]+)\s)?([A-ZÅÄÖ][a-zåäöé-]+)\s(\d{1,3})(?:\s?[&,]\s?\d{1,3})*$")
UNIT_RE = re.compile(r"\s+(?:lgh\s*\d+|\d+\s*tr\b|vån(?:ing)?\s*\d+|uppg\s*\w+).*$", re.I)


def clean_street(street: str) -> str:
    """'Junkergatan 1  Lgh 1201' -> 'Junkergatan 1'; 'Hemvärnsgatan 15  7 Tr' -> 'Hemvärnsgatan 15'."""
    return re.sub(r"\s+", " ", UNIT_RE.sub("", street or "")).strip(" ,")


def report_text(cache: Cache, idx, orgnr: str) -> Optional[str]:
    rep = latest_report(idx, orgnr)
    if not rep:
        return None
    period_end, url, member = rep
    key = f"{url}|{member}"
    hit = cache.get("report_text", key)
    if hit is not None:
        return hit
    xhtml = read_report_xhtml(url, member)
    text = report_plain_text(xhtml) if xhtml else ""
    cache.put("report_text", key, text)
    return text


def asset_candidates(name: str, text: Optional[str]) -> list[dict]:
    """Asset addresses and designations, best first. Each: kind, value, evidence."""
    out: list[dict] = []
    seen = set()

    def add(kind: str, value: str, evidence: str, town: Optional[str] = None):
        if value.lower() not in seen:
            seen.add(value.lower())
            out.append({"kind": kind, "value": value, "evidence": evidence.strip(), "town": town})

    text = text or ""
    for m in STREET_RE.finditer(text):
        ctx = text[max(0, m.start() - 120): m.end() + 60]
        if PROPERTY_CONTEXT.search(ctx) and not NOT_ASSET_CONTEXT.search(ctx):
            add("street", f"{m.group(1)} {m.group(2)}", f"annual report: '...{ctx}...'")
    rest = re.sub(r"\s+", " ", COMPANY_WORDS.sub(" ", name or "")).strip(" ,-")
    m = STREET_RE.search(rest)
    if m:
        add("street", f"{m.group(1)} {m.group(2)}", f"company name: '{name}'")
    for m in DESIGNATION_RE.finditer(text):
        ctx = text[max(0, m.start() - 60): m.end() + 40]
        if re.search(r"fastighet", ctx, re.I):
            add("designation", f"{m.group(1)} {m.group(2)}", f"annual report: '...{ctx}...'")
    m = NAME_BLOCK_RE.match(rest)
    if m and not STREET_RE.search(rest):
        add("designation", f"{m.group(2)} {m.group(3)}", f"company name: '{name}'", town=m.group(1))
    return out


def company_address(scb: Optional[dict], address_raw: Optional[str]) -> dict:
    """The company's address: SCB/Bolagsverket street address, else the registered address as is."""
    site = pick_site(scb, address_raw, None)
    if site["address"]:
        return {**site, "address": clean_street(site["address"]), "location_type": "company address",
                "address_source": f"company address, {site['address_source']}"}
    parts = (address_raw or "").split("$") + [""] * 4
    street, co, city, postal = (p.strip() for p in parts[:4])
    if not street and scb:
        street, co, city, postal = (scb.get(k, "").strip() for k in ("Gatuadress", "COAdress", "PostOrt", "PostNr"))
    if "okänd" in f"{street} {city}".lower():  # SCB writes 'Okänd adress, 00000 OKÄND' when it has none
        return {"address": "", "postal_code": "", "city": "", "location_type": "company address",
                "address_source": "no company address on record"}
    why = "law firm or accountant" if LAWYERISH.search(f"{co} {street}") else "c/o or box address"
    return {"address": clean_street(street).title(), "postal_code": postal, "city": city.title(),
            "location_type": "company address",
            "address_source": f"registered address, {why}{f' ({co})' if co else ''}, likely not the site"}


PLACE_TYPES = {"city_block", "neighbourhood", "quarter", "hamlet", "isolated_dwelling", "farm", "locality",
               "village", "industrial", "commercial", "retail", "residential", "farmyard", "building", "yes"}
MAX_PLACE_KM = 25


km = km_between


def find_place(geo: Geocoder, block: str, town: str) -> Optional[dict]:
    """A block, farm or place named `block` within MAX_PLACE_KM of `town`.

    Property designations name a block (kvarter) or tract (trakt). OpenStreetMap often has
    the block or the farm/hamlet of the same name. The distance check stops a same-named
    place elsewhere in Sweden from being used.
    """
    anchor, _ = geo.locate({"address": "", "city": town, "postal_code": ""}) if town else (None, None)
    if anchor is None:
        return None
    for query in (f"{block}, {town}", block):
        for h in geo.search(query):
            if h["name"].casefold() == block.casefold() and h["type"] in PLACE_TYPES and km(h, anchor) <= MAX_PLACE_KM:
                return h
    return None


NAME_TOWN_RE = re.compile(r"\bi\s+([A-ZÅÄÖ][a-zåäö]+(?:-[A-ZÅÄÖ]?[a-zåäö]+)?)\b")
FIRST_WORD_RE = re.compile(r"^([A-ZÅÄÖ][a-zåäö]+)\s+\S")


def name_town(geo: Geocoder, name: str, near: Optional[dict]) -> Optional[tuple[str, dict]]:
    """A town in the company name: '... i Funäsdalen', or a leading town ('Jönköping Hotel Apartments AB').

    Several places can share a name ('By'). Then the one nearest `near` (the company address)
    is used, and without `near` the name is too ambiguous to use.
    """
    m = NAME_TOWN_RE.search(name or "")
    if m:
        town, types = m.group(1), {"city", "town", "village", "hamlet", "suburb", "quarter", "neighbourhood"}
    else:
        m = FIRST_WORD_RE.match(name or "")
        if not m:
            return None
        town, types = m.group(1), {"city", "town", "village"}  # stricter, so 'Svenska ...' does not pass
    hits = [h for h in geo.search(town) if h["name"].casefold() == town.casefold() and h["type"] in types]
    if len(hits) == 1:
        return town, hits[0]
    if hits and near:
        return town, min(hits, key=lambda h: km(h, near))
    towns = [h for h in hits if h["type"] in ("city", "town")]
    return (town, towns[0]) if len(towns) == 1 else None  # 'Lindesberg' the town, not a same-named hamlet


def unique_street_hit(geo: Geocoder, street: str) -> Optional[dict]:
    """The street address anywhere in Sweden, if OpenStreetMap has exactly one building/house there."""
    hits = [h for h in geo.search(street) if h["category"] in ("building", "place") or h["type"] in ("house", "industrial")]
    return hits[0] if len(hits) == 1 else None


def locate_asset(r: dict, scb: Optional[dict], text: Optional[str], geo: Geocoder) -> dict:
    """Location for one company row (needs name, address_raw); returns the fields to update."""
    base = company_address(scb, r.get("address_raw"))
    city, postal = base["city"], base["postal_code"]
    for c in asset_candidates(r.get("name") or "", text):
        town = (c["town"] or city).title()
        if c["kind"] == "street":
            site = {"address": c["value"], "city": town, "postal_code": postal if town == city else ""}
            hit, level = geo.locate(site)
            source = f"asset address from the {c['evidence'].split(':')[0]}"
            if not (hit and level in ("address", "street")):
                hit, level = unique_street_hit(geo, c["value"]), "address"
                site = {"address": c["value"], "city": "", "postal_code": ""}
                source += ", town not stated: the only match for the street address in Sweden"
            if hit:
                return {**site, "lat": round(hit["lat"], 6), "lon": round(hit["lon"], 6), "geo_precision": level,
                        "location_type": "asset", "address_source": source,
                        "asset_evidence": c["evidence"][:300]}
        else:  # property designation: find the block / tract name near the town
            block = re.sub(r"\s\d.*$", "", c["value"])
            hit = find_place(geo, block, town)
            if hit:
                return {"address": c["value"], "city": town, "postal_code": "",
                        "lat": round(hit["lat"], 6), "lon": round(hit["lon"], 6), "geo_precision": "area",
                        "location_type": "asset",
                        "address_source": f"property designation from the {c['evidence'].split(':')[0]}, "
                                          f"located by the block/place name '{block}'",
                        "asset_evidence": c["evidence"][:300]}
    hit, level = geo.locate(base)
    # A town in the name beats a company address that is a lawyer's office, unlocated, or far away.
    nt = name_town(geo, r.get("name") or "", hit)
    if nt and nt[0].casefold() in base["city"].casefold():
        nt = None  # the company address is already in that town ('By' in 'By Kyrkby')
    if nt and (not hit or "likely not the site" in base["address_source"] or km(hit, nt[1]) > MAX_PLACE_KM):
        town, h = nt
        if not (base["address"] or base["city"]):
            why = "there is no company address on record"
        elif not hit:
            why = f"the company address ({base['address']}, {base['city']}) could not be located"
        elif "likely not the site" in base["address_source"]:
            why = f"the company address ({base['address']}, {base['city']}) looks like an office, not the site"
        else:
            why = f"the company address ({base['address']}, {base['city']}) is over {MAX_PLACE_KM} km away"
        return {"address": "", "city": town, "postal_code": "", "lat": round(h["lat"], 6), "lon": round(h["lon"], 6),
                "geo_precision": "area", "location_type": "asset",
                "address_source": f"town in the company name ('{town}'); {why}",
                "asset_evidence": f"company name: '{r.get('name')}'"}
    out = {**base, "asset_evidence": None, "lat": None, "lon": None, "geo_precision": None}
    if hit:
        out.update(lat=round(hit["lat"], 6), lon=round(hit["lon"], 6), geo_precision=level)
    return out
