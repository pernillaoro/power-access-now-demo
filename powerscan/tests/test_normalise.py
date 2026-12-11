"""Normaliser (task 8): examples, boundaries and Properties 9–11.

**Validates: Requirements 11.6, 12.1–12.13**
"""
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import extract_listing
from src.models import Extracted, RawListing
from src.normalise import kw_from_amps, normalise, priority_label
from src.write_output import render_flags

P1, P2, P3, UNKNOWN = "P1 (≥500 kW)", "P2 (50–500 kW)", "P3 (<50 kW)", "Unknown – ranked by size"
AMPS_BASIS = "Amps → kW at 400 V, cos φ 0.95"
STATED_BASIS = "kW/MW as stated"


def norm_text(text: str):
    raw = RawListing(source="t", url="https://example.invalid/1", kind="Rent", text=text)
    return normalise(extract_listing(raw))


# -- brief §11.5 examples ----------------------------------------------------------------

@pytest.mark.parametrize(
    "text, kw, priority, stated",
    [
        ("Elkapacitet om 800 A", 527, P1, "800 A"),
        ("250 ampere in i fastigheten", 165, P2, "250 A"),
        ("strömkapacitet på 1 600 A", 1053, P1, "1600 A"),
        ("2,4 MW abonnerad effekt", 2400, P1, "2.4 MW"),
        ("20 MW gasanslutning samt 7 MW strömanslutning", 7000, P1, "7 MW"),
    ],
)
def test_brief_examples(text, kw, priority, stated):
    record = norm_text(text)
    assert record.kw_norm == kw
    assert record.priority == priority
    assert record.stated_connection == stated


def test_charger_is_ignored():
    record = norm_text("Tre 500 kW snabbladare")
    assert record.kw_norm is None and record.priority == UNKNOWN
    assert record.basis is None and record.stated_connection is None


def test_reference_table():
    # Prioritisation document table: 250 A ≈ 165, 400 A ≈ 263, 630 A ≈ 415, 1000 A ≈ 658.
    assert [kw_from_amps(a) for a in (250, 400, 630, 1000, 1600)] == [165, 263, 415, 658, 1053]


def test_stated_voltage_is_used():
    record = norm_text("Högspänning 10 kV, abonnemang 61 A")
    assert record.kw_norm is None  # 61 A is below the 63 A floor
    record = norm_text("Matning 10 kV med servis 100 A")
    assert record.kw_norm == round(math.sqrt(3) * 10_000 * 100 * 0.95 / 1000)
    assert record.basis == "Amps → kW at 10 kV (stated), cos φ 0.95"


@pytest.mark.parametrize("amps, flagged", [(4000, False), (4001, True)])
def test_check_figure_amps_boundary(amps, flagged):
    record = normalise(Extracted(source="t", url="u", kind="Rent", max_amps=amps, amps_text=f"{amps} A"))
    assert ("check figure" in record.flags) is flagged


@pytest.mark.parametrize("kw, flagged", [(50000, False), (50001, True)])
def test_check_figure_kw_boundary(kw, flagged):
    record = normalise(Extracted(source="t", url="u", kind="Rent", kw_stated=kw, kw_stated_text=f"{kw} kW"))
    assert ("check figure" in record.flags) is flagged
    assert record.kw_norm == kw  # the row is kept, only flagged


def test_power_mentioned_omitted_when_figure_present():
    assert render_flags(["power mentioned"], has_kw=True) == ""
    assert render_flags(["power mentioned"], has_kw=False) == "power mentioned (no figure)"


# -- Property 9 --------------------------------------------------------------------------

@settings(max_examples=200)
@given(st.integers(min_value=0, max_value=10_000), st.sampled_from([230, 400, 690, 10_000, 20_000]))
def test_property_9_amps_formula(amps, voltage):
    expected = round(math.sqrt(3) * voltage * amps * 0.95 / 1000) if amps >= 63 else None
    assert kw_from_amps(amps, voltage) == expected


# -- Property 10 -------------------------------------------------------------------------

@settings(max_examples=200)
@given(
    st.one_of(st.none(), st.integers(min_value=63, max_value=10_000)),
    st.one_of(st.none(), st.integers(min_value=50, max_value=200_000).map(float)),
)
def test_property_10_kw_norm_is_max(amps, stated):
    record = normalise(Extracted(
        source="t", url="u", kind="Rent",
        max_amps=amps, amps_text=f"säkring {amps} A" if amps else None,
        kw_stated=stated, kw_stated_text=f"{stated:g} kW" if stated else None,
        kw_text=f"{stated:g} kW" if stated else None,
    ))
    from_amps = kw_from_amps(amps)
    present = [v for v in (from_amps, stated) if v is not None]
    assert record.kw_norm == (max(present) if present else None)
    if from_amps is not None and (stated is None or from_amps > stated):
        assert record.basis == AMPS_BASIS and record.stated_connection == f"{amps} A"
    elif stated is not None:
        assert record.basis == STATED_BASIS and record.stated_connection == f"{stated:g} kW"
    else:
        assert record.basis is None and record.stated_connection is None


# -- Property 11 -------------------------------------------------------------------------

RANK = {P1: 1, P2: 2, P3: 3, UNKNOWN: 4}


@settings(max_examples=200)
@given(
    st.floats(min_value=0.01, max_value=1e6, allow_nan=False),
    st.floats(min_value=0.01, max_value=1e6, allow_nan=False),
)
def test_property_11_priority_monotonic(a, b):
    low, high = sorted((a, b))
    assert RANK[priority_label(high)] <= RANK[priority_label(low)]


@pytest.mark.parametrize("kw, label", [(None, UNKNOWN), (49.99, P3), (50, P2), (499.99, P2), (500, P1)])
def test_priority_boundaries(kw, label):
    assert priority_label(kw) == label
