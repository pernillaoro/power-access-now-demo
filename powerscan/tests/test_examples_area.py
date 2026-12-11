"""Example and boundary tests for `extract.area` (Requirements 8.5, 8.6)."""
import pytest

from src.extract import area
from src.models import ListingRef, RawListing

URL = "https://example.se/lokaler/stockholm/kontor-123"


def make(title="", text="", raw_area=None, card_text=None, card_area=None, url=URL):
    ref = ListingRef(source="test", url=url, kind="Rent", card_text=card_text,
                     card_area_m2=card_area)
    raw = RawListing(source="test", url=url, kind="Rent", title=title, text=text,
                     area_m2=raw_area)
    return ref, raw


# --- Requirement 8.6: fixture example ----------------------------------------------

@pytest.mark.parametrize("field", ["title", "text", "card_text"])
def test_range_example_returns_8300(field):
    ref, raw = make(**{field: "Lokaler om 300–8 300 m² i Bollnäs"})
    assert area(ref, raw) == 8300


def test_range_example_from_dicts():
    raw = {"url": URL, "title": "", "text": "300–8 300 m²"}
    assert area(None, raw) == 8300


# --- Requirement 8.5: bounds 10 ≤ value ≤ 1,000,000 --------------------------------

@pytest.mark.parametrize(
    "stated, expected",
    [
        ("9 m²", None),
        ("10 m²", 10),
        ("1 000 000 m²", 1_000_000),
        ("1 000 001 m²", None),
    ],
)
def test_text_boundaries(stated, expected):
    ref, raw = make(title=f"Lokal {stated}")
    assert area(ref, raw) == expected


@pytest.mark.parametrize(
    "value, expected",
    [(9, None), (10, 10), (1_000_000, 1_000_000), (1_000_001, None)],
)
def test_adapter_field_boundaries(value, expected):
    ref, raw = make(raw_area=value)
    assert area(ref, raw) == expected


@pytest.mark.parametrize("bad", ["9 m²", "1 000 001 m²"])
def test_out_of_bounds_title_falls_through_to_next_candidate(bad):
    ref, raw = make(title=f"Lokal {bad}", raw_area=None, card_text="Kontor 450 kvm",
                    text="Lokalen om 600 m².")
    assert area(ref, raw) == 450


def test_out_of_bounds_slug_falls_through_to_title():
    ref, raw = make(url="https://example.se/lokal/forrad-9-kvm-solna", title="Lager 900 m²")
    assert area(ref, raw) == 900


@pytest.mark.parametrize("bad", [9, 1_000_001])
def test_out_of_bounds_adapter_field_falls_through_to_description(bad):
    ref, raw = make(raw_area=bad, text="Totalt 2 500 m² lager.")
    assert area(ref, raw) == 2500


def test_all_candidates_out_of_bounds_returns_none():
    ref, raw = make(url="https://example.se/lokal/forrad-5-kvm", title="Box 9 m²",
                    raw_area=1_000_001, card_area=3, card_text="8 kvm",
                    text="Yta 1 000 001 m²")
    assert area(ref, raw) is None
