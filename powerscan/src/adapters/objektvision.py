"""Objektvision browser-export adapter (Requirements 17.7, 17.8, 19.1).

Objektvision shows a Cloudflare bot check to scripts. The pipeline never requests
objektvision.se. A human collects listings in a signed-in browser and saves them as a
UTF-8 CSV with these columns (extra columns are ignored):

    url, kind, title, address, town, text, published, area_m2

`kind` is Rent, Buy or Buy (land); `published` is YYYY-MM-DD or blank; `text` is the
listing description (from the first "Beskrivning" to "Ditt meddelande").
"""
from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from src.adapters.base import Adapter, SourceUnavailable
from src.clean import between_markers, strip_filenames
from src.models import ListingRef, RawListing

MISSING_NOTE = "browser export missing; Cloudflare check requires a human-operated browser"
KINDS = {"rent": "Rent", "buy": "Buy", "buy (land)": "Buy (land)", "land": "Buy (land)"}


class ObjektvisionAdapter(Adapter):
    def __init__(self, config, fetcher, export_path: Path):
        super().__init__(config, fetcher)
        self.export_path = export_path

    @property
    def contacts_network(self) -> bool:
        return False

    def list(self) -> Iterator[ListingRef]:
        if not self.export_path.exists():
            raise SourceUnavailable(MISSING_NOTE)
        self.notes.append(f"read from browser export {self.export_path.name}; objektvision.se not contacted")
        with self.export_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                url = (row.get("url") or "").strip()
                if not url:
                    continue
                kind = KINDS.get((row.get("kind") or "").strip().lower(), self.config.default_kind)
                yield self.ref(url, kind=kind, payload=row)

    def fetch(self, ref: ListingRef) -> RawListing | None:
        row = ref.payload or {}
        markers = self.config.get("description_markers") or {}
        text = between_markers(row.get("text") or "", markers.get("start"), markers.get("end"))
        published = (row.get("published") or "").strip()
        area = (row.get("area_m2") or "").replace(" ", "").strip()
        return RawListing(
            source=ref.source,
            url=ref.url,
            kind=ref.kind,
            title=(row.get("title") or "").strip(),
            address=(row.get("address") or "").strip(),
            town=(row.get("town") or "").strip(),
            text=strip_filenames(text),
            published=date.fromisoformat(published[:10]) if published else None,
            area_m2=int(float(area)) if area else None,
        )
