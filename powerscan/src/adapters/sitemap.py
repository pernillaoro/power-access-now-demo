"""Shared sitemap adapter (Vasakronan, Castellum, Balder, Wihlborgs, Platzer, ...)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from urllib.parse import urljoin

from src.adapters.base import Adapter, SourceUnavailable
from src.models import ListingRef, RawListing

MAX_DEPTH = 3


def sitemap_locs(xml_text: str) -> tuple[bool, list[str]]:
    """(is a sitemap index, <loc> values) of a sitemap document."""
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    is_index = root.tag.endswith("sitemapindex")
    locs = [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text and e.text.strip()]
    return is_index, locs


class SitemapAdapter(Adapter):
    def _pattern(self) -> re.Pattern[str]:
        return re.compile(self.config.get("url_pattern") or ".")

    def _child_pattern(self) -> re.Pattern[str] | None:
        pattern = self.config.get("child_sitemap_pattern")
        return re.compile(pattern) if pattern else None

    def _walk(self, url: str, depth: int, seen: set[str]) -> Iterator[str]:
        if url in seen or depth > MAX_DEPTH:
            return
        seen.add(url)
        body = self.get(url)
        if body is None:
            if depth == 0:
                raise SourceUnavailable(f"sitemap not readable: {url}")
            return
        try:
            is_index, locs = sitemap_locs(body)
        except ET.ParseError as exc:
            raise SourceUnavailable(f"sitemap not valid XML: {url} ({exc})") from None
        if is_index:
            child_pattern = self._child_pattern()
            for loc in locs:
                if child_pattern is None or child_pattern.search(loc):
                    yield from self._walk(urljoin(url, loc), depth + 1, seen)
        else:
            for loc in locs:
                yield urljoin(url, loc)

    def list(self) -> Iterator[ListingRef]:
        pattern = self._pattern()
        emitted: set[str] = set()
        for entry in self.config.entry_points:
            url = entry["url"] if isinstance(entry, dict) else entry
            for loc in self._walk(url, 0, set()):
                if pattern.search(loc) and loc not in emitted:
                    emitted.add(loc)
                    yield self.ref(loc)

    def fetch(self, ref: ListingRef) -> RawListing | None:
        page = self.get(ref.url)
        if page is None:
            return None
        return self.html_listing(ref, page)
