"""Example and boundary tests for `extract.amps` (Requirements 9.2, 9.7, 9.8, 9.9)."""
import pytest

from src.extract import amps


# --- Requirements 9.7, 9.8: address-like figures are not amperes ---------------------


@pytest.mark.parametrize(
    "text",
    [
        "Röste 1429 A-F, Bollnäs",
        "Norra Bulltoftavägen 65 A",
    ],
)
def test_address_fixture_returns_no_amps(text):
    assert amps(text) == (None, None, None)


# --- Requirement 9.9: space-grouped thousands --------------------------------------


def test_stromkapacitet_1600_a():
    value, context, _ = amps("strömkapacitet på 1 600 A")
    assert value == 1600
    assert "1 600 A" in context


def test_stromkapacitet_1600_a_with_nbsp():
    value, _, _ = amps("strömkapacitet på 1\u00a0600 A")
    assert value == 1600


# --- Requirement 9.2: bounds 16..10,000 inclusive ------------------------------------


@pytest.mark.parametrize("unit", ["A", "ampere"])
@pytest.mark.parametrize(
    "figure, expected",
    [
        ("15", None),
        ("16", 16),
        ("10 000", 10000),
        ("10 001", None),
    ],
)
def test_amps_bounds(figure, unit, expected):
    value, _, _ = amps(f"Huvudsäkring {figure} {unit} finns i fastigheten.")
    assert value == expected


def test_amps_four_digit_value_without_separator():
    value, _, _ = amps("Elkapacitet 9999 A i servisen.")
    assert value == 9999


def test_out_of_range_value_does_not_hide_valid_one():
    value, _, _ = amps("Huvudsäkring 15 A, utbyggbar till 63 A ström.")
    assert value == 63
