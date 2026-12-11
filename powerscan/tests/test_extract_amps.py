"""Unit tests for `extract.amps` detection, rejection and context (Requirements 9.1–9.9, 12.2)."""
import pytest

from src.extract import amps


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("strömkapacitet på 1 600 A", 1600),         # Req 9.9: space thousands separator
        ("Elkapacitet om 800 A", 800),
        ("250 ampere in i fastigheten", 250),         # word unit needs no keyword
        ("Huvudsäkring 250 A", 250),                  # capitalised word that is a keyword
        ("400 A säkring finns", 400),                 # keyword after the unit
        ("Huvudsäkring\u00a01\u00a0000 A", 1000),     # non-breaking space separator
    ],
)
def test_accepted_values(text, expected):
    assert amps(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "Röste 1429 A-F, Bollnäs",                    # Req 9.7: A-<capital>
        "Norra Bulltoftavägen 65 A",                  # Req 9.8: street number
        "Elnätet når Storgatan 120 A",                 # street suffix despite keyword
        "Ström finns, se Lindholmen 28 A",            # capitalised place word
        "Lokalen har 200 A",                          # bare A without a keyword
        "Säkring 12 A",                               # below 16 A
        "Strömkapacitet 20 000 A",                    # above 10,000 A
        "Säkring 400 a",                              # lowercase a is not the unit
        "",
        None,
    ],
)
def test_rejected_values(text):
    assert amps(text) == (None, None, None)


def test_largest_value_wins_with_context_window():
    text = "x" * 100 + " Elcentral 63 A och huvudsäkring 400 A i servisen. " + "y" * 100
    value, context, kv = amps(text)
    assert value == 400
    start = text.index("400 A")
    assert context == text[start - 60:start + len("400 A") + 60].strip()
    assert kv is None


def test_voltage_in_context_is_captured_as_kv():
    assert amps("Matning 10 kV, abonnemang 250 A") == (250, "Matning 10 kV, abonnemang 250 A", 10.0)
    assert amps("Servis 0,4 kV med säkring 400 A")[2] == 0.4


def test_voltage_outside_context_is_ignored():
    text = "Högspänning 10 kV." + " " * 80 + "Säkring 400 A"
    assert amps(text)[0] == 400
    assert amps(text)[2] is None
