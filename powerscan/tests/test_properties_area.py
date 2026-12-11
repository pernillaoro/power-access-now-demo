"""Property test for `extract.area` range and grouping parsing (design Property 1).

**Validates: Requirements 8.2, 8.3, 8.4**
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import area
from src.models import ListingRef, RawListing

URL = "https://example.se/lokaler/stockholm/kontor-123"
UNITS = st.sampled_from(["m²", "m2", "kvm"])
VALUES = st.integers(min_value=10, max_value=1_000_000)


def _grouped(n: int) -> str:
    """`1600` -> `1 600`, `1000000` -> `1 000 000`."""
    return f"{n:,}".replace(",", " ")


@st.composite
def numbers(draw, value):
    """Render `value` either plain or with space thousands grouping."""
    return _grouped(value) if draw(st.booleans()) else str(value)


@st.composite
def area_ranges(draw):
    """(text, expected) for `"a–b unit"` with 10 ≤ a ≤ b ≤ 1,000,000."""
    b = draw(VALUES)
    a = draw(st.integers(min_value=10, max_value=b))
    sep = draw(st.sampled_from(["–", "-"]))
    before = draw(st.sampled_from(["", " "]))
    after = draw(st.sampled_from(["", " "]))
    unit_gap = draw(st.sampled_from(["", " "]))
    unit = draw(UNITS)
    text = f"{draw(numbers(a))}{before}{sep}{after}{draw(numbers(b))}{unit_gap}{unit}"
    return text, b


@st.composite
def single_areas(draw):
    """(text, expected) for `"a unit"` with 10 ≤ a ≤ 1,000,000."""
    a = draw(VALUES)
    unit_gap = draw(st.sampled_from(["", " "]))
    text = f"{draw(numbers(a))}{unit_gap}{draw(UNITS)}"
    return text, a


def _area_of_description(text: str) -> int | None:
    ref = ListingRef(source="test", url=URL, kind="Rent")
    raw = RawListing(source="test", url=URL, kind="Rent", title="", text=f"Lokal om {text} i centrum.")
    return area(ref, raw)


# Feature: property-power-scan, Property 1: Area range returns the upper bound
@settings(max_examples=200)
@given(st.one_of(area_ranges(), single_areas()))
def test_area_returns_upper_bound_of_range_or_single_value(case):
    text, expected = case
    assert _area_of_description(text) == expected
