"""Property test for power unit conversion and largest-value selection (design Property 5).

**Validates: Requirements 10.1, 10.2, 10.3, 10.7**
"""
import math
import re

from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import kw_from, power
from src.rules import regex, threshold

UNITS = ["kW", "kVA", "MW", "MVA"]
# Words placed between statements so the greedy figure group never merges two figures.
# None of them contains an Exclusion_Terms substring (checked below).
FILLER = ["och", "samt", "plus", "lokal med", "effekt", "totalt", "i fastigheten"]


def _grouped(n: int) -> str:
    """`1600` -> `1 600`, `1000000` -> `1 000 000`."""
    return f"{n:,}".replace(",", " ")


@st.composite
def statements(draw):
    """(rendered statement, expected kW) for one figure that converts to ≥50 kW."""
    unit = draw(st.sampled_from(UNITS))
    whole = draw(st.integers(min_value=0, max_value=999_999))
    decimals = draw(st.sampled_from(["", "", "5", "25", "4", "75"]))
    expected = kw_from(float(f"{whole}.{decimals or '0'}"), unit)
    if expected < threshold("kw_min"):
        # Lift the figure over the threshold instead of discarding the example.
        whole += 50
        expected = kw_from(float(f"{whole}.{decimals or '0'}"), unit)
    number = _grouped(whole) if draw(st.booleans()) else str(whole)
    if decimals:
        number += f",{decimals}"
    gap = draw(st.sampled_from(["", " "]))
    return f"{number}{gap}{unit}", expected


@st.composite
def power_texts(draw):
    """(text, expected max kW) for 1–6 statements joined by safe filler words."""
    items = draw(st.lists(statements(), min_size=1, max_size=6))
    parts = [draw(st.sampled_from(FILLER)).capitalize()]
    for i, (rendered, _) in enumerate(items):
        if i:
            parts.append(draw(st.sampled_from(FILLER)))
        parts.append(rendered)
    parts.append(draw(st.sampled_from(FILLER)) + ".")
    return " ".join(parts), max(kw for _, kw in items)


def test_filler_has_no_exclusion_terms():
    exclusion = regex("exclusion")
    assert not any(exclusion.search(word) for word in FILLER)


@settings(max_examples=200)
@given(power_texts())
def test_power_returns_largest_converted_value(case):
    text, expected = case
    kw, context = power(text)
    assert kw is not None, text
    assert math.isclose(kw, expected, rel_tol=1e-9), (text, kw, expected)
    assert context is not None and context in text
    assert re.search(r"(kW|kVA|MW|MVA)\b", context)


@settings(max_examples=200)
@given(st.floats(allow_nan=False, allow_infinity=False, min_value=-1e300, max_value=1e300))
def test_mw_is_thousand_times_kw(v):
    assert kw_from(v, "MW") == 1000 * kw_from(v, "kW")
    assert kw_from(v, "MVA") == kw_from(v, "MW")
    assert kw_from(v, "kVA") == kw_from(v, "kW")
