"""Ranker (Requirement 14): sort Master_Rows and assign dense ranks."""
from __future__ import annotations

from collections.abc import Iterable

from src.filter import strong_flags
from src.models import MasterRow


def sort_key(row: MasterRow) -> tuple:
    """Requirement 14.1 order with the 14.2 `(Address, Link)` tie-break."""
    has_kw = row.kw_norm is not None
    has_strong = bool(strong_flags() & set(row.power_flags))
    has_size = row.size_m2 is not None
    return (
        not has_kw,
        -(row.kw_norm or 0.0),
        not has_strong,
        not has_size,
        -(row.size_m2 or 0),
        row.address,
        row.link,
    )


def rank(rows: Iterable[MasterRow]) -> list[MasterRow]:
    """Return the rows sorted per Requirement 14 with `rank` set to 1..N (14.3)."""
    ordered = sorted(rows, key=sort_key)
    for position, row in enumerate(ordered, start=1):
        row.rank = position
    return ordered
