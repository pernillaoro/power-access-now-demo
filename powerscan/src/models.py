"""Lightweight record types from the design "Data model" section.

Pipeline order: ListingRef -> RawListing -> Extracted -> Normalised -> MasterRow.
Each later stage extends the previous record, so every field set by an adapter or the
Extractor stays available downstream (Inclusion_Filter, Deduplicator, Ranker, State_Store).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import date
from typing import Any


@dataclass
class ListingRef:
    """A listing found on a list/search page or sitemap, before its detail page is fetched."""

    source: str
    url: str
    kind: str  # "Rent" | "Buy" | "Buy (land)"
    card_text: str | None = None
    card_area_m2: int | None = None
    card_type: str | None = None
    # Publication date when the list card states it (lets --since skip a fetch).
    published: date | None = None
    # Structured record for sources that deliver the whole listing in the list step
    # (json-api, browser export); `fetch` then needs no extra request.
    payload: dict[str, Any] | None = None


@dataclass
class RawListing:
    """A fetched detail page, reduced to the fields the Extractor needs.

    `area_m2` is an optional area field an adapter can fill from structured data
    on the detail page (Requirement 8.1, "an area field provided by the Source_Adapter").
    `in_sweden` is False when the source places the listing outside Sweden (Requirement 2.5).
    """

    source: str
    url: str
    kind: str
    title: str = ""
    address: str = ""
    town: str = ""
    text: str = ""
    published: date | None = None
    area_m2: int | None = None
    in_sweden: bool = True


@dataclass
class Extracted(RawListing):
    """A RawListing plus the figures and flags read by the Extractor (Requirements 8–11).

    `area_m2` holds the area chosen under Requirement 8.1 (it replaces the adapter value).
    `amps_text` / `kw_text` are the ±60-char contexts of the winning figures;
    `kw_stated_text` is the stated figure and unit as written, e.g. `2.4 MW`.
    `flags` holds raw flag names in canonical order: transformer, HV, datacenter,
    power mentioned.
    """

    max_amps: int | None = None
    amps_text: str | None = None
    amps_voltage_kv: float | None = None
    kw_stated: float | None = None
    kw_stated_text: str | None = None
    kw_text: str | None = None
    flags: list[str] = field(default_factory=list)


# Fields of Normalised stored as dates; serialised as YYYY-MM-DD.
_DATE_FIELDS = ("published", "first_seen")


@dataclass
class Normalised(Extracted):
    """An Extracted record plus the Normaliser output (Requirement 12).

    `flags` may additionally contain `check figure` (Requirement 12.10).
    `power_text` is the context of the figure that set kW_norm (amps or stated kW), or None.
    `priority` is always set; `kw_norm`, `basis` and `stated_connection` are None when no
    connection size is known (Requirement 12.9).
    `first_seen` is filled from the State_Store (Requirement 15).
    """

    kw_from_amps: int | None = None
    kw_norm: float | None = None
    basis: str | None = None
    stated_connection: str | None = None
    priority: str = ""
    power_text: str | None = None
    first_seen: date | None = None

    @property
    def key(self) -> str:
        """The Listing id `<source>|<url>` used by the State_Store (Requirement 15.1)."""
        return f"{self.source}|{self.url}"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict; dates become `YYYY-MM-DD` strings."""
        data = asdict(self)
        for name in _DATE_FIELDS:
            value = data[name]
            data[name] = value.isoformat() if value is not None else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Normalised:
        """Rebuild a record from `to_dict` output; unknown keys are ignored."""
        known = {f.name for f in fields(cls)}
        values = {name: value for name, value in data.items() if name in known}
        for name in _DATE_FIELDS:
            value = values.get(name)
            if isinstance(value, str) and value:
                values[name] = date.fromisoformat(value)
            elif value == "":
                values[name] = None
        if "flags" in values:
            values["flags"] = list(values["flags"] or [])
        return cls(**values)


# Requirement 3.3: Master header row, exact strings in order.
MASTER_COLUMNS: tuple[str, ...] = (
    "Rank",
    "Priority",
    "Connection kW (normalised)",
    "Stated connection",
    "Basis",
    "Power flags",
    "Address",
    "Town / area",
    "Size m²",
    "Rent / Buy",
    "Source(s)",
    "Link",
    "Power text from listing",
    "First seen",
    "Published",
)


@dataclass
class MasterRow:
    """One de-duplicated premises on the Master sheet (Requirement 3.3).

    Attributes map one-to-one, in order, to MASTER_COLUMNS. `power_flags` holds raw
    flag names (including `power mentioned` and `check figure`); rendering into the
    `Power flags` cell is the Output_Writer's job (Requirements 11.5, 11.6).
    """

    rank: int = 0
    priority: str = ""
    kw_norm: float | None = None
    stated_connection: str | None = None
    basis: str | None = None
    power_flags: list[str] = field(default_factory=list)
    address: str = ""
    town: str = ""
    size_m2: int | None = None
    kind: str = ""
    sources: list[str] = field(default_factory=list)
    link: str = ""
    power_text: str | None = None
    first_seen: date | None = None
    published: date | None = None

    @classmethod
    def from_normalised(cls, record: Normalised) -> MasterRow:
        """Build an unranked single-source Master_Row from one Normalised record."""
        return cls(
            priority=record.priority,
            kw_norm=record.kw_norm,
            stated_connection=record.stated_connection,
            basis=record.basis,
            power_flags=list(record.flags),
            address=record.address,
            town=record.town,
            size_m2=record.area_m2,
            kind=record.kind,
            sources=[record.source],
            link=record.url,
            power_text=record.power_text,
            first_seen=record.first_seen,
            published=record.published,
        )
