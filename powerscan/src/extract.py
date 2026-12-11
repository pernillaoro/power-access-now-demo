"""Extractor: reads area, amperes, kW/MW figures and flags from listing text (Requirements 8–11).

All regexes and thresholds come from config/rules.yaml via `src.rules`.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import fields as dataclass_fields
from functools import lru_cache
from typing import Any, NamedTuple
from urllib.parse import unquote, urlsplit

from src.models import Extracted, ListingRef, RawListing
from src.rules import regex, rules, threshold, window

# Non-breaking and narrow no-break spaces are common thousands separators on
# Swedish sites; treat them as the plain space the area regex expects (Req 8.4).
_SPACE_VARIANTS = str.maketrans({"\u00a0": " ", "\u202f": " ", "\u2009": " "})
# In URL slugs the unit is joined by a dash ("-1600-kvm"); turn that dash into a space.
_SLUG_UNIT_DASH = re.compile(r"-(?=(?:m²|m2|kvm)(?![a-z0-9]))", re.IGNORECASE)


def _field(obj: Any, name: str) -> Any:
    """Read `name` from a dataclass/object or a dict; None when absent."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _to_int(digits: str) -> int:
    """Parse a digit string where spaces separate thousands groups (`1 600` -> 1600)."""
    return int(digits.replace(" ", ""))


def _in_bounds(value: int) -> bool:
    return threshold("area_min_m2") <= value <= threshold("area_max_m2")


def _area_from_text(text: str | None) -> int | None:
    """Return the first area in `text`, using the upper bound of a range (Req 8.2–8.4).

    Returns None when there is no area or the first area is outside the bounds (Req 8.5).
    """
    if not text:
        return None
    match = regex("area").search(text.translate(_SPACE_VARIANTS))
    if match is None:
        return None
    value = _to_int(match.group(2) or match.group(1))
    return value if _in_bounds(value) else None


def _area_from_field(value: Any) -> int | None:
    """Return an adapter-provided area value (number or digit string) if within bounds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = int(value)
    else:
        digits = str(value).translate(_SPACE_VARIANTS).strip()
        if not re.fullmatch(r"\d{1,3}(?: \d{3})+|\d+", digits):
            return _area_from_text(digits)
        number = _to_int(digits)
    return number if _in_bounds(number) else None


def _slug_text(url: str | None) -> str | None:
    """Return the URL path with dashes before a unit turned into spaces."""
    if not url:
        return None
    path = unquote(urlsplit(url).path)
    return _SLUG_UNIT_DASH.sub(" ", path)


def _area_candidates(ref: Any, raw: Any) -> Iterator[int | None]:
    """Yield area candidates in the Requirement 8.1 order, lazily."""
    url = _field(raw, "url") or _field(ref, "url")
    yield _area_from_text(_slug_text(url))
    yield _area_from_text(_field(raw, "title"))
    yield _area_from_field(_field(raw, "area_m2"))
    yield _area_from_field(_field(ref, "card_area_m2"))
    yield _area_from_text(_field(ref, "card_text"))
    yield _area_from_text(_field(raw, "text"))


def area(ref: Any, raw: Any) -> int | None:
    """Return the listing area in m² from the first valid candidate (Requirement 8).

    Candidate order: URL slug, title, adapter-provided area field (RawListing.area_m2,
    then ListingRef.card_area_m2), list card text, first area in the description.
    `ref` and `raw` may be ListingRef/RawListing objects, dicts with the same keys, or None.
    """
    for candidate in _area_candidates(ref, raw):
        if candidate is not None:
            return candidate
    return None


# --- Amperes (Requirement 9) and stated voltage (Requirement 12.2) -------------------

# The word directly before a figure, separated from it by whitespace only (Req 9.4).
_PRECEDING_WORD = re.compile(r"(\w+)\s+$")
# "1429 A-F": a bare A joined by a dash to a capital letter is an address/range (Req 9.5).
_A_DASH_CAPITAL = re.compile(r"[-–][A-ZÅÄÖ]")


def _search_in(pattern: re.Pattern[str], text: str, lo: int, hi: int) -> bool:
    """True when `pattern` has a match starting in text[lo:hi].

    Searches the full string from `lo` so `\\b` and look-behinds see the real
    neighbouring characters instead of an artificial slice boundary.
    """
    lo = max(lo, 0)
    if lo >= hi:
        return False
    match = pattern.search(text, lo)
    return match is not None and match.start() < hi


def _keyword_near(text: str, start: int, end: int) -> bool:
    """Power_Keyword_Pattern in the 45 chars before the figure or 25 after the unit (Req 9.3)."""
    keyword = regex("power_keyword")
    before = window("amps_keyword_before")
    after = window("amps_keyword_after")
    return _search_in(keyword, text, start - before, start) or _search_in(
        keyword, text, end, end + after
    )


def _follows_street_word(text: str, start: int) -> bool:
    """True when the figure directly follows a street/place word (Req 9.4)."""
    # A bounded look-back keeps this linear on long descriptions.
    word_match = _PRECEDING_WORD.search(text[max(start - 100, 0):start])
    if word_match is None:
        return False
    word = word_match.group(1)
    if regex("street_suffix").search(word):
        return True
    return word[0].isupper() and not regex("power_keyword").search(word)


def _valid_amps(text: str, match: re.Match[str]) -> int | None:
    """Return the ampere value of `match`, or None when Requirement 9.2–9.5 rejects it."""
    value = _to_int(match.group(1))
    if not threshold("amps_min") <= value <= threshold("amps_max"):
        return None
    if match.group(2) == "A":
        start, end = match.start(), match.end()
        if not _keyword_near(text, start, end):
            return None
        if _follows_street_word(text, start):
            return None
        if _A_DASH_CAPITAL.match(text, end):
            return None
    return value


def _voltage_kv(text: str, lo: int, hi: int) -> float | None:
    """First kV figure lying fully inside text[lo:hi], as a float (Req 12.2)."""
    for match in regex("voltage_kv", case_sensitive=True).finditer(text):
        if match.start() < lo:
            continue
        if match.end() > hi:
            break
        kv = float(match.group(1).replace(",", "."))
        if kv > 0:
            return kv
    return None


def amps(text: str | None) -> tuple[int | None, str | None, float | None]:
    """Return (largest valid ampere value, ±60-char context, stated voltage in kV).

    Candidates come from the case-sensitive ampere regex (Req 9.1). Values outside
    16–10,000 are dropped (9.2). A bare `A` needs a power keyword nearby (9.3) and must
    not be a house number after a street/place word (9.4) or an `A-<capital>` form (9.5).
    The largest remaining value wins, with the text 60 chars either side as context (9.6);
    a kV figure inside that context is returned as the stated voltage (12.2).
    Returns (None, None, None) when no valid value exists.
    """
    if not text:
        return None, None, None
    # Same length as the input, so match offsets stay valid for context slicing.
    text = text.translate(_SPACE_VARIANTS)
    best: tuple[int, re.Match[str]] | None = None
    for match in regex("amps", case_sensitive=True).finditer(text):
        value = _valid_amps(text, match)
        if value is not None and (best is None or value > best[0]):
            best = (value, match)
    if best is None:
        return None, None, None
    value, match = best
    reach = window("context_chars")
    lo, hi = max(match.start() - reach, 0), min(match.end() + reach, len(text))
    return value, text[lo:hi].strip(), _voltage_kv(text, lo, hi)


# --- kW / kVA / MW / MVA (Requirement 10) --------------------------------------------

# Multiplier to kW per unit as written; kVA and MVA are counted as kW (Req 10.3).
_KW_PER_UNIT = {"kW": 1.0, "kVA": 1.0, "MW": 1000.0, "MVA": 1000.0}
# The well-formed number at the end of the greedy figure group: optional space-grouped
# thousands and an optional decimal part (Req 10.2). Anchored at the end so stray
# leading digits/separators the greedy group swallowed ("120, 500 kW") are ignored.
_TRAILING_NUMBER = re.compile(r"(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?$")
# The first word after the unit, skipping punctuation/space such as "kW-laddare" (Req 10.5).
_NEXT_WORD = re.compile(r"[\W_]*(\w+)")


class PowerFigure(NamedTuple):
    """One accepted power statement."""

    kw: float          # value converted to kW
    stated: str        # figure and unit as written, "." as decimal separator ("2.4 MW")
    context: str       # text within 60 chars either side of the figure


def kw_from(value: float, unit: str) -> float:
    """Convert a stated `value` in `unit` (kW, kVA, MW or MVA) to kW (Req 10.3)."""
    try:
        return value * _KW_PER_UNIT[unit]
    except KeyError:
        raise ValueError(f"unknown power unit: {unit!r}") from None


def _parse_figure(group: str) -> tuple[float, int] | None:
    """Parse the figure group of a power match into (value, offset of the number in group).

    `,` is a decimal comma, a space between digit groups a thousands separator (Req 10.2).
    Trailing separators captured by the greedy group are dropped ("500 " -> 500).
    """
    trimmed = group.rstrip(" ,.")
    number = _TRAILING_NUMBER.search(trimmed)
    if number is None:
        return None
    value = float(number.group(0).replace(" ", "").replace(",", "."))
    return value, number.start()


def _format_stated(value: float, unit: str) -> str:
    """Render a stated figure with `.` as decimal separator: `2.4 MW`, `550 kW`."""
    figure = str(int(value)) if value.is_integer() else repr(value)
    return f"{figure} {unit}"


def _excluded(text: str, start: int, end: int) -> bool:
    """True when Requirement 10.5 or 10.6 removes the figure spanning text[start:end]."""
    exclusion = regex("exclusion")
    next_word = _NEXT_WORD.match(text, end)
    if next_word is not None and exclusion.search(next_word.group(1)):
        return True
    reach = window("context_chars")
    around = text[max(start - reach, 0):end + reach]
    return bool(exclusion.search(around)) and not regex("grid").search(around)


def power_figure(text: str | None) -> PowerFigure | None:
    """Return the largest valid power statement in `text`, or None (Requirement 10).

    Figures come from the case-sensitive power regex (10.1) and are parsed with a decimal
    comma and space thousands separator (10.2), converted to kW (10.3), dropped below
    50 kW (10.4), dropped when an exclusion term is the first word after the unit (10.5)
    or appears within 60 chars without a grid term in the same window (10.6). The largest
    remaining value wins, with 60 chars either side as context (10.7).
    """
    if not text:
        return None
    # Same length as the input, so match offsets stay valid for context slicing.
    text = text.translate(_SPACE_VARIANTS)
    best: PowerFigure | None = None
    for match in regex("power", case_sensitive=True).finditer(text):
        parsed = _parse_figure(match.group(1))
        if parsed is None:
            continue
        value, offset = parsed
        unit = match.group(2)
        kw = kw_from(value, unit)
        if kw < threshold("kw_min"):
            continue
        start, end = match.start(1) + offset, match.end()
        if _excluded(text, start, end):
            continue
        if best is None or kw > best.kw:
            reach = window("context_chars")
            context = text[max(start - reach, 0):end + reach].strip()
            best = PowerFigure(kw, _format_stated(value, unit), context)
    return best


def power(text: str | None) -> tuple[float | None, str | None]:
    """Return (largest valid power value in kW, ±60-char context); (None, None) if none."""
    figure = power_figure(text)
    if figure is None:
        return None, None
    return figure.kw, figure.context


# --- Power flags (Requirement 11) ----------------------------------------------------


@lru_cache(maxsize=1)
def _flag_patterns() -> tuple[tuple[str, tuple[re.Pattern[str], ...]], ...]:
    """Compile `flags` from rules.yaml as (name, patterns) pairs in file order.

    Each pattern is case-insensitive unless its entry sets `case_sensitive: true`.
    """
    compiled = []
    for name, entries in rules()["flags"].items():
        patterns = tuple(
            re.compile(entry["pattern"], 0 if entry.get("case_sensitive") else re.IGNORECASE)
            for entry in entries
        )
        compiled.append((name, patterns))
    return tuple(compiled)


def flags(text: str | None) -> list[str]:
    """Return the Power flags whose patterns match `text` (Requirements 11.1–11.4).

    `transformer`, `datacenter` and `power mentioned` match case-insensitively; `HV`
    matches `högspänning|mellanspänning` case-insensitively or a `<n> kV` token
    case-sensitively. Flags come back once each in the rules.yaml order (transformer,
    HV, datacenter, power mentioned). Empty or None text yields an empty list.
    """
    if not text:
        return []
    text = text.translate(_SPACE_VARIANTS)
    return [
        name
        for name, patterns in _flag_patterns()
        if any(pattern.search(text) for pattern in patterns)
    ]


# --- Whole listing -------------------------------------------------------------------


def extract_listing(raw: RawListing, ref: ListingRef | None = None) -> Extracted:
    """Run every extractor over one listing and return an Extracted record.

    Area uses the Requirement 8.1 candidate order over `ref` and `raw`; amperes, power
    figures and flags are read from `raw.text`, the cleaned description.
    """
    max_amps, amps_text, voltage_kv = amps(raw.text)
    figure = power_figure(raw.text)
    values = {f.name: getattr(raw, f.name) for f in dataclass_fields(RawListing)}
    values["area_m2"] = area(ref, raw)
    return Extracted(
        **values,
        max_amps=max_amps,
        amps_text=amps_text,
        amps_voltage_kv=voltage_kv,
        kw_stated=figure.kw if figure else None,
        kw_stated_text=figure.stated if figure else None,
        kw_text=figure.context if figure else None,
        flags=flags(raw.text),
    )
