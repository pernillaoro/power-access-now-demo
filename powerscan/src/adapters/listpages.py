"""List-page adapter for sources whose listing anchors are found by their text (Fabege, Catena)."""
from __future__ import annotations

import re
from collections.abc import Iterator
from urllib.parse import urljoin

from src.adapters.base import Adapter, SourceUnavailable, text_of
from src.extract import area
from src.models import ListingRef, RawListing

_ANCHOR = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.S | re.I)
MAX_PAGES = 200


def anchors(page: str, base_url: str, contains: str, exclude: str | None = None) -> list[tuple[str, str]]:
    """(absolute href, visible text) of anchors whose text contains `contains`."""
    found = []
    for href, inner in _ANCHOR.findall(page):
        text = text_of(inner)
        if contains.lower() not in text.lower():
            continue
        if exclude and exclude in href:
            continue
        found.append((urljoin(base_url, href), text))
    return found


class AnchorListAdapter(Adapter):
    def _pages(self, template: str) -> Iterator[str]:
        if "{page}" not in template:
            yield template
            return
        for page in range(1, MAX_PAGES + 1):
            yield template.format(page=page, prev_page=page - 1)

    def list(self) -> Iterator[ListingRef]:
        contains = self.config.get("anchor_text_contains") or ""
        exclude = self.config.get("exclude_href_contains")
        emitted: set[str] = set()
        for entry in self.config.entry_points:
            template = entry["url"] if isinstance(entry, dict) else entry
            for number, url in enumerate(self._pages(template), start=1):
                page = self.get(url)
                if page is None:
                    if number == 1:
                        raise SourceUnavailable(f"list page not readable: {url}")
                    break
                new = 0
                for href, text in anchors(page, url, contains, exclude):
                    if href in emitted:
                        continue
                    emitted.add(href)
                    new += 1
                    card_area = area({"card_text": text}, None)
                    yield self.ref(href, card_text=text, card_area_m2=card_area)
                if new == 0:
                    break

    def fetch(self, ref: ListingRef) -> RawListing | None:
        page = self.get(ref.url)
        if page is None:
            return None
        return self.html_listing(ref, page)
