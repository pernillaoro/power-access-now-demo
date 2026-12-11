"""Newsec json-api adapter: one JSON request returns every vacant premises.

Contact persons (name, phone, e-mail) are present in the API but never read (Req 19.4).
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from src.adapters.base import Adapter, SourceUnavailable, text_of
from src.clean import strip_filenames
from src.models import ListingRef, RawListing

SKIP_KEYS = {"contactPerson", "images", "featuredImage", "image", "url"}


def _strings(obj: Any) -> list[str]:
    """Human text inside a JSON value, without contact data or image URLs."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for k, v in obj.items() if k not in SKIP_KEYS for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def item_to_raw(item: dict[str, Any], ref: ListingRef) -> RawListing:
    heading = item.get("headingSection") or {}
    address = item.get("address") or {}
    street = heading.get("address") or address.get("address") or item.get("title") or ""
    town = heading.get("city") or address.get("city") or ""
    area_name = address.get("area")
    if area_name and area_name != town:
        town = f"{town}, {area_name}" if town else area_name
    parts = [item.get("description") or "", *_strings(item.get("infoSections") or [])]
    text = strip_filenames(" ".join(text_of(p) for p in parts if p))
    size = item.get("size")
    country = (address.get("country") or "").strip().lower()
    return RawListing(
        source=ref.source,
        url=ref.url,
        kind=ref.kind,
        title=str(item.get("title") or ""),
        address=str(street).strip(),
        town=str(town).strip(),
        text=text,
        # `updated` is a change time, not a publication date, so Published stays blank.
        published=None,
        area_m2=int(size) if isinstance(size, (int, float)) else None,
        in_sweden=country in ("", "sverige", "sweden"),
    )


class NewsecAdapter(Adapter):
    def list(self) -> Iterator[ListingRef]:
        url = self.config.entry_points[0]
        url = url["url"] if isinstance(url, dict) else url
        body = self.get(url)
        if body is None:
            raise SourceUnavailable(f"Newsec API not readable: {url}")
        try:
            items = json.loads(body)
        except json.JSONDecodeError as exc:
            raise SourceUnavailable(f"Newsec API returned invalid JSON ({exc})") from None
        template = self.config.get("listing_url_template")
        for item in items if isinstance(items, list) else []:
            if not item.get("id"):
                continue
            yield self.ref(
                template.format(id=item["id"]),
                card_text=item.get("propertyCardString"),
                card_type=item.get("propertyType"),
                payload=item,
            )

    def fetch(self, ref: ListingRef) -> RawListing | None:
        # The API already returned the full record; no extra request.
        return item_to_raw(ref.payload or {}, ref)
