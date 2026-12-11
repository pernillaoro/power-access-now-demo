"""Unit tests for `extract.flags` (Requirements 11.1–11.4)."""
import pytest

from src.extract import flags


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Egen nätstation på tomten", ["transformer"]),                 # Req 11.1
        ("Fastigheten har EGNA TRANSFORMATORER", ["transformer"]),
        ("Trafo i källaren", ["transformer"]),
        ("Högspänning finns indraget", ["HV"]),                         # Req 11.2
        ("Anslutning via mellanspänning", ["HV"]),
        ("Matning 10 kV", ["HV"]),
        ("Matning 20kV från nätet", ["HV"]),
        ("Tidigare serverhall", ["datacenter"]),                        # Req 11.3
        ("Lämplig som DATACENTER", ["datacenter"]),
        ("God elkapacitet", ["power mentioned"]),                       # Req 11.4
        ("Lokalen är uppsäkrad", ["power mentioned"]),
        ("Förstärkt el i hela huset", ["power mentioned"]),
    ],
)
def test_single_flag_detected(text, expected):
    assert flags(text) == expected


@pytest.mark.parametrize("text", ["Matning 10 KV", "Matning 10 kv", "Spänning 10kVA"])
def test_kv_token_is_case_sensitive(text):
    assert "HV" not in flags(text)


@pytest.mark.parametrize("text", ["Trafostation", "Trafokiosk"])
def test_trafo_needs_word_boundary(text):
    assert flags(text) == []


def test_flags_in_canonical_order_without_duplicates():
    text = (
        "Uppsäkrad lokal, tidigare datahall. 10 kV högspänning. "
        "Egen transformator och nätstation."
    )
    assert flags(text) == ["transformer", "HV", "datacenter", "power mentioned"]


@pytest.mark.parametrize("text", [None, "", "Kontor 500 m² med fönster"])
def test_no_flags(text):
    assert flags(text) == []
