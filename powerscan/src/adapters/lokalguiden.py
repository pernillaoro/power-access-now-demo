"""Lokalguiden adapter: list pages with embedded JSON, detail pages with `singlePremises`.

Reuses the parsing approach of `scraping/scrape_lokalguiden.py` (embedded JSON instead
of HTML scraping). Requirement 17.9: the detail page is fetched only when the list card
shows an area of at least 1,000 m² or one of the industrial types.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote

from src.adapters.base import Adapter, SourceUnavailable, text_of
from src.clean import between_markers, clean_html, strip_filenames
from src.models import ListingRef, RawListing

BASE = "https://www.lokalguiden.se"
_LIST_JSON = re.compile(r"var\s+backendSsrMatches\s*=\s*")
_DETAIL_JSON = re.compile(r"var\s+singlePremises\s*=\s*")
TEXT_FIELDS = [
    "shortDescription", "description", "floorPlan", "surroundings", "other", "heating",
    "signAbility", "rentInformation", "includedInRent", "parking", "communication",
]
MAX_PAGES = 1000


def embedded_json(page: str, marker: re.Pattern[str]) -> dict[str, Any] | None:
    match = marker.search(page or "")
    if not match:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(page[match.end():])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _date_from(value: Any) -> date | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, tz=timezone.utc).date()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", value):
        return date.fromisoformat(value[:10])
    return None


def prefilter(card_area: int | None, card_types: list[str], min_area: int, types: list[str]) -> bool:
    """Fetch the detail page exactly when area >= min_area or a listed type is present."""
    if card_area is not None and card_area >= min_area:
        return True
    wanted = {t.casefold() for t in types}
    return any(t.casefold() in wanted for t in card_types)


def card_ref(adapter: Adapter, ad: dict[str, Any]) -> ListingRef | None:
    slug = ad.get("slug")
    if not slug:
        return None
    types = [t.get("type") or t.get("name") or "" for t in ad.get("types") or []]
    area = ad.get("areaMax")
    card_text = " · ".join(
        str(x) for x in (ad.get("address"), ad.get("city"), ad.get("areaString"), ", ".join(types)) if x
    )
    return adapter.ref(
        f"{BASE}/lokal/{quote(slug)}",
        card_text=card_text,
        card_area_m2=int(area) if isinstance(area, (int, float)) else None,
        card_type=", ".join(types),
        published=_date_from(ad.get("lastPublishedAt")),
    )


def parse_detail(page: str, ref: ListingRef, markers: dict[str, str] | None = None) -> RawListing | None:
    data = embedded_json(page, _DETAIL_JSON)
    if data is None:
        # Fallback: the visible page between the configured markers.
        markers = markers or {}
        text = between_markers(strip_filenames(clean_html(page)), markers.get("start"), markers.get("end"))
        if not text:
            return None
        return RawListing(source=ref.source, url=ref.url, kind=ref.kind, text=text, published=ref.published)
    area = data.get("area") or {}
    city = data.get("city") or {}
    region = data.get("userDefinedRegion") or ""
    town = ", ".join(x for x in (region, city.get("name") if isinstance(city, dict) else city) if x)
    text = " ".join(text_of(str(data[k])) for k in TEXT_FIELDS if isinstance(data.get(k), str) and data[k])
    is_sale = str(data.get("isRealEstate")).lower() == "true"
    max_area = area.get("max") if isinstance(area, dict) else None
    return RawListing(
        source=ref.source,
        url=ref.url,
        kind="Buy" if is_sale else ref.kind,
        title=str(data.get("shortDescription") or ""),
        address=str(data.get("address") or "").strip(),
        town=town,
        text=strip_filenames(text),
        published=_date_from(data.get("lastPublishedAt")) or ref.published,
        area_m2=int(max_area) if isinstance(max_area, (int, float)) else None,
    )


class LokalguidenAdapter(Adapter):
    def list(self) -> Iterator[ListingRef]:
        template = self.config.entry_points[0]
        template = template["url"] if isinstance(template, dict) else template
        offset, total = 0, None
        for page_number in range(1, MAX_PAGES + 1):
            page = self.get(template.format(page=page_number))
            data = embedded_json(page or "", _LIST_JSON)
            if data is None:
                if page_number == 1:
                    raise SourceUnavailable("Lokalguiden list page has no backendSsrMatches data")
                break
            total = data.get("total", 0)
            ads = data.get("ads") or []
            for ad in ads:
                ref = card_ref(self, ad)
                if ref is not None:
                    yield ref
            offset += data.get("limit") or len(ads)
            if not ads or offset >= total:
                break

    def should_fetch(self, ref: ListingRef) -> bool:
        rule = self.config.get("prefilter") or {}
        card_types = [t.strip() for t in (ref.card_type or "").split(",") if t.strip()]
        return prefilter(ref.card_area_m2, card_types, rule.get("min_area_m2", 1000), rule.get("types", []))

    def fetch(self, ref: ListingRef) -> RawListing | None:
        page = self.get(ref.url)
        if page is None:
            return None
        return parse_detail(page, ref, self.config.get("description_markers"))
