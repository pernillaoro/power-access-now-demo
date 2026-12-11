"""Inclusion_Filter (Requirement 2): keep listings likely to have a large connection."""
from __future__ import annotations

from typing import Any

from src.rules import rules, threshold


def strong_flags() -> frozenset[str]:
    """`transformer`, `HV`, `datacenter` (glossary Strong_Flag)."""
    return frozenset(rules()["strong_flags"])


def _get(row: Any, *names: str) -> Any:
    for name in names:
        if isinstance(row, dict) and name in row:
            return row[name]
        if hasattr(row, name):
            return getattr(row, name)
    return None


def include(row: Any) -> bool:
    """True when the row is in Sweden and meets at least one scope rule (Req 2.1–2.5).

    Accepts a Normalised record (`area_m2`, `flags`, `in_sweden`) or a MasterRow
    (`size_m2`, `power_flags`). Every commercial type and Rent/Buy kind is accepted (2.6).
    """
    if _get(row, "in_sweden") is False:
        return False
    kw = _get(row, "kw_norm")
    size = _get(row, "area_m2", "size_m2")
    flags = _get(row, "flags", "power_flags") or []
    if kw is not None and kw >= threshold("include_kw"):
        return True
    if size is not None and size >= threshold("include_m2"):
        return True
    return bool(strong_flags() & set(flags))
