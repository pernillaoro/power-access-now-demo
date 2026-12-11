"""Deduplicator (Requirement 13): merge records of the same premises into one Master_Row."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping

from src.models import MasterRow, Normalised
from src.rules import threshold

_FIRST_NUMBER = re.compile(r"\d+")
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")


def _fold(text: str) -> str:
    """Lowercase and strip accents (`Göteborg` -> `goteborg`)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def address_key(address: str | None) -> str:
    """Street name + first house number, folded and without spaces/dots/dashes (Req 13.1).

    `Kantyxegatan 3` -> `kantyxegatan3`; `Munksjögatan 8–10` -> `munksjogatan8`.
    Returns "" when the address has no street name or no house number (Req 13.8).
    """
    folded = _fold(address or "")
    number = _FIRST_NUMBER.search(folded)
    if number is None:
        return ""
    street = _NOT_ALNUM.sub("", folded[: number.start()])
    if not street:
        return ""
    return f"{street}{number.group(0)}"


def areas_compatible(a: int | None, b: int | None) -> bool:
    """True when either area is missing or they differ by at most 10 % of the larger."""
    if a is None or b is None:
        return True
    larger = max(a, b)
    if larger == 0:
        return True
    return abs(a - b) <= threshold("dedupe_area_tol") * larger


def should_merge(a: Normalised, b: Normalised) -> bool:
    """The pairwise merge rule of Requirements 13.2–13.5 and 13.8."""
    if a.source == b.source:
        return False
    key = address_key(a.address)
    if not key or key != address_key(b.address):
        return False
    return areas_compatible(a.area_m2, b.area_m2)


def _strength(record: Normalised) -> tuple:
    """Winner order: highest kW_norm, then most flags, then largest area (Req 13.6).

    The URL is a final tie-break so the choice is the same on every run.
    """
    return (
        record.kw_norm if record.kw_norm is not None else -1.0,
        len(record.flags),
        record.area_m2 if record.area_m2 is not None else -1,
        _neg_text(record.url),
    )


def _neg_text(text: str) -> tuple[int, ...]:
    # Sorting descending on strength; invert code points so the smaller URL wins ties.
    return tuple(-ord(c) for c in text)


def merge_group(group: list[Normalised], names: Mapping[str, str] | None = None) -> MasterRow:
    """Build one Master_Row from a merge group (Requirements 13.6, 13.7)."""
    names = names or {}
    winner = max(group, key=_strength)
    row = MasterRow.from_normalised(winner)
    areas = [r.area_m2 for r in group if r.area_m2 is not None]
    row.size_m2 = max(areas) if areas else None
    row.sources = sorted({names.get(r.source, r.source) for r in group}, key=str.casefold)
    dates = [r.first_seen for r in group if r.first_seen is not None]
    row.first_seen = min(dates) if dates else None
    row.link = winner.url
    return row


def group_records(records: Iterable[Normalised]) -> list[list[Normalised]]:
    """Group records so each group holds one premises.

    A record joins an existing group only when it may merge with every member, which
    also keeps two records of the same source apart (Req 13.5). Strongest records are
    placed first, so the order of the input does not change the result.
    """
    groups: list[list[Normalised]] = []
    by_key: dict[str, list[list[Normalised]]] = {}
    for record in sorted(records, key=_strength, reverse=True):
        key = address_key(record.address)
        if key:
            for group in by_key.get(key, []):
                if all(should_merge(record, member) for member in group):
                    group.append(record)
                    break
            else:
                group = [record]
                groups.append(group)
                by_key.setdefault(key, []).append(group)
        else:
            groups.append([record])
    return groups


def dedupe(records: Iterable[Normalised], names: Mapping[str, str] | None = None) -> list[MasterRow]:
    """Merge records into unranked Master_Rows. `names` maps source ids to display names."""
    return [merge_group(group, names) for group in group_records(records)]
