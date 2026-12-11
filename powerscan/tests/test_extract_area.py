"""Unit tests for `extract.area` candidate order and parsing (Requirements 8.1–8.5)."""
from src.extract import area
from src.models import ListingRef, RawListing

URL = "https://example.se/lokaler/stockholm/kontor-123"


def make(url=URL, title="", text="", raw_area=None, card_text=None, card_area=None):
    ref = ListingRef(source="test", url=url, kind="Rent", card_text=card_text,
                     card_area_m2=card_area)
    raw = RawListing(source="test", url=url, kind="Rent", title=title, text=text,
                     area_m2=raw_area)
    return ref, raw


def test_slug_wins_over_all_other_candidates():
    ref, raw = make(url="https://example.se/lokal/industrilokal-1600-kvm-bollnas",
                    title="Lager 900 m²", raw_area=800, card_text="700 m²", text="600 m²")
    assert area(ref, raw) == 1600


def test_title_wins_over_adapter_field_card_and_description():
    ref, raw = make(title="Lager 900 m²", raw_area=800, card_area=750,
                    card_text="700 m²", text="600 m²")
    assert area(ref, raw) == 900


def test_adapter_field_wins_over_card_and_description():
    ref, raw = make(raw_area=800, card_area=750, card_text="700 m²", text="600 m²")
    assert area(ref, raw) == 800
    ref, raw = make(card_area=750, card_text="700 m²", text="600 m²")
    assert area(ref, raw) == 750


def test_card_text_wins_over_description():
    ref, raw = make(card_text="Kontor · 700 kvm", text="Lokalen om 600 m² ...")
    assert area(ref, raw) == 700


def test_first_area_in_description_is_used_last():
    ref, raw = make(text="Lokal om 600 m2 med förråd 40 m2.")
    assert area(ref, raw) == 600


def test_no_candidate_returns_none():
    ref, raw = make(text="Inga ytor angivna.")
    assert area(ref, raw) is None


def test_range_returns_upper_bound_with_space_thousands():
    ref, raw = make(text="Ytor från 300–8 300 m² i flera plan.")
    assert area(ref, raw) == 8300
    ref, raw = make(title="Kontor 1 200 - 2 500 kvm")
    assert area(ref, raw) == 2500


def test_space_is_thousands_separator():
    ref, raw = make(title="Industrilokal 1 600 m²")
    assert area(ref, raw) == 1600
    ref, raw = make(title="Lager 12\u00a0500 m²")  # non-breaking space
    assert area(ref, raw) == 12500


def test_slug_range_returns_upper_bound():
    ref, raw = make(url="https://example.se/lokal/lager-500-2000-kvm")
    assert area(ref, raw) == 2000


def test_out_of_bounds_value_falls_through_to_next_candidate():
    ref, raw = make(title="Förråd 5 m²", raw_area=2_000_000, card_text="1 000 001 kvm",
                    text="Lokal om 1 600 m²")
    assert area(ref, raw) == 1600


def test_accepts_dicts_and_missing_ref():
    raw = {"url": URL, "title": "Kontor 450 m²", "text": ""}
    assert area(None, raw) == 450
    ref = {"url": URL, "card_area_m2": "1 600", "card_text": None}
    assert area(ref, {"url": URL, "title": "", "text": ""}) == 1600
