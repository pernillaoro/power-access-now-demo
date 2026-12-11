"""Source_Adapter protocol and shared HTML helpers (Requirements 17.4–17.6)."""
from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import Iterator
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit

from src.clean import between_markers, clean_html, strip_filenames
from src.fetch import PoliteFetcher
from src.models import Extracted, ListingRef, RawListing
from src.registry import SourceConfig


class SourceUnavailable(RuntimeError):
    """The source cannot be scanned this run; the message goes to Coverage."""


class Adapter:
    """`list()` yields ListingRefs lazily; `fetch(ref)` returns a RawListing or None."""

    def __init__(self, config: SourceConfig, fetcher: PoliteFetcher | None):
        self.config = config
        self.fetcher = fetcher
        # Extra notes for Coverage (known gaps, method details).
        self.notes: list[str] = []

    @property
    def contacts_network(self) -> bool:
        return True

    def list(self) -> Iterator[ListingRef]:  # pragma: no cover - interface
        raise NotImplementedError

    def fetch(self, ref: ListingRef) -> RawListing | None:  # pragma: no cover - interface
        raise NotImplementedError

    def should_fetch(self, ref: ListingRef) -> bool:
        """Pre-filter on the list card; default fetches every listing."""
        return True

    def keep(self, extracted: Extracted) -> bool:
        """Post-extraction keep rule; default keeps every listing."""
        return True

    # -- helpers ----------------------------------------------------------------------
    def get(self, url: str) -> str | None:
        if self.fetcher is None:
            raise SourceUnavailable("no fetcher configured")
        return self.fetcher.get(url)

    def ref(self, url: str, **extra: Any) -> ListingRef:
        return ListingRef(source=self.config.id, url=url, kind=extra.pop("kind", self.config.default_kind), **extra)

    def html_listing(self, ref: ListingRef, page: str) -> RawListing:
        """Generic detail-page reader used by the sitemap and list-page adapters."""
        return parse_detail_html(
            page,
            ref,
            drop_blocks=self.config.get("drop_blocks") or [],
            markers=self.config.get("description_markers") or {},
            town_path=self.config.get("town_from_path"),
        )


# -- generic detail-page parsing ------------------------------------------------------

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_LDJSON = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_STREET_WORD = r"[A-ZÅÄÖÉÜ][\wåäöéüÅÄÖ.\-]*"
# "Kantyxegatan 2", "Norra Bulltoftavägen 65 A", "Munksjögatan 8–10", "Västberga Allé 60".
STREET_ADDRESS = re.compile(
    rf"({_STREET_WORD}(?:\s(?:{_STREET_WORD}|[a-zåäö]+)){{0,3}}\s\d{{1,4}}(?:\s?[A-Za-z](?![\wåäö]))?(?:\s?[–-]\s?\d{{1,4}})?)"
)
_STREET_SUFFIX = re.compile(
    r"(gatan|gata|vägen|väg|gränd|torg|torget|allén|allé|plan|backe|backen|stig|stigen|led|leden|kajen|stråket|esplanaden|parken)\b",
    re.I,
)
_TITLE_SPLIT = re.compile(r"\s*(?:\||,| - | – | · )\s*")
_BRAND_WORDS = re.compile(r"lediga?|lokal|kontor|hyra|till salu|kvm|m²|m2|fastighet|\bab\b", re.I)


def text_of(fragment: str | None) -> str:
    return " ".join(html_lib.unescape(_TAG.sub(" ", fragment or "")).split())


def _meta(page: str, prop: str) -> str:
    match = re.search(
        rf"<meta[^>]+(?:property|name)=[\"']{re.escape(prop)}[\"'][^>]*content=[\"']([^\"']*)[\"']",
        page,
        re.I,
    ) or re.search(
        rf"<meta[^>]+content=[\"']([^\"']*)[\"'][^>]*(?:property|name)=[\"']{re.escape(prop)}[\"']",
        page,
        re.I,
    )
    return html_lib.unescape(match.group(1)).strip() if match else ""


def _walk(obj: Any) -> Iterator[dict]:
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk(value)


def ld_address(page: str) -> tuple[str, str, date | None]:
    """(streetAddress, addressLocality, datePosted) of the listing in JSON-LD, if any.

    Organisation addresses (the landlord's head office) are ignored.
    """
    street = town = ""
    posted: date | None = None
    for block in _LDJSON.findall(page):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for node in _walk(data):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if posted is None and isinstance(node.get("datePosted"), str):
                try:
                    posted = date.fromisoformat(node["datePosted"][:10])
                except ValueError:
                    pass
            if "Organization" in kinds or "Corporation" in kinds:
                continue
            address = node.get("address")
            if isinstance(address, dict) and not street:
                street = str(address.get("streetAddress") or "").strip()
                town = str(address.get("addressLocality") or "").strip()
    return street, town, posted


def find_street(*candidates: str) -> str:
    """The first street address in the candidates; street-suffix matches win (Req 3.10)."""
    fallback = ""
    for candidate in candidates:
        if not candidate:
            continue
        for match in STREET_ADDRESS.finditer(candidate):
            value = match.group(1).strip()
            if _STREET_SUFFIX.search(value):
                return value
            fallback = fallback or value
    return fallback


def _slug_words(segment: str) -> str:
    words = unquote(segment).replace("_", "-").split("-")
    return " ".join(w.capitalize() for w in words if w)


def town_from_title(title: str, address: str) -> str:
    """Parts of the page title after the address that look like a place name."""
    parts = [p.strip() for p in _TITLE_SPLIT.split(title or "") if p.strip()]
    places = []
    for part in parts:
        if address and (address in part or part in address):
            continue
        if _BRAND_WORDS.search(part) or re.search(r"\d", part) or len(part) > 40:
            continue
        places.append(part)
    # The last part is usually the site name; drop it when there are several.
    if len(places) > 1:
        places = places[:-1] if len(parts) > 2 else places
    return ", ".join(places[:2])


def town_from_path(url: str, indexes: list[int] | None) -> str:
    if not indexes:
        return ""
    segments = [s for s in urlsplit(url).path.split("/") if s]
    names = [_slug_words(segments[i]) for i in indexes if -len(segments) <= i < len(segments)]
    return ", ".join(n for n in names if n)


def parse_detail_html(
    page: str,
    ref: ListingRef,
    *,
    drop_blocks: list[str] | None = None,
    markers: dict[str, str] | None = None,
    town_path: list[int] | None = None,
) -> RawListing:
    title = _meta(page, "og:title") or text_of((_TITLE.search(page) or [None, ""])[1])
    h1s = [text_of(h) for h in _H1.findall(page)]
    ld_street, ld_town, posted = ld_address(page)
    text = strip_filenames(clean_html(page, drop_blocks))
    markers = markers or {}
    if markers:
        text = between_markers(text, markers.get("start"), markers.get("end"))
    address = find_street(ld_street, *h1s, title, ref.card_text or "")
    town = ld_town or town_from_path(ref.url, town_path) or town_from_title(title, address)
    return RawListing(
        source=ref.source,
        url=ref.url,
        kind=ref.kind,
        title=title,
        address=address,
        town=town.title() if town.isupper() else town,
        text=text,
        published=posted or ref.published,
    )
