"""Sanity checks for the config files created by the scaffold (Requirements 17.1, 17.2)."""
import re
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parent.parent / "config"
METHODS = {"sitemap", "list-pages", "json-api", "keyword-search", "browser-export", "skip"}
KINDS = {"Rent", "Buy", "Buy (land)", "both"}
# Brief §9 source names, one entry each (rows 13–16 and 28–34 split per source).
BRIEF_SOURCES = {
    "Objektvision", "Lokalguiden", "Vasakronan", "Castellum", "Balder", "Fabege", "Blocket",
    "Hemnet", "Vakanser.se", "Wihlborgs", "Platzer", "Newsec", "Cushman & Wakefield", "CBRE",
    "JLL", "Colliers", "Svensk Fastighetsförmedling", "Fastighetsbyrån", "Municipal land",
    "Atrium Ljungberg", "Hufvudstaden", "Corem", "Sagax", "NP3", "Catena", "Ludvig & Co",
    "Bolagsplatsen", "Flex offices", "Verksamhetslokaler.se", "Municipal premises banks",
    "Social media",
}


def load(name):
    return yaml.safe_load((CONFIG / name).read_text(encoding="utf-8"))


def test_sources_cover_brief_with_required_fields():
    sources = load("sources.yaml")["sources"]
    assert {s["name"] for s in sources} == BRIEF_SOURCES
    assert len({s["id"] for s in sources}) == len(sources)
    for s in sources:
        assert isinstance(s["priority"], int)
        assert s["kind"] in KINDS
        assert s["method"] in METHODS
        assert isinstance(s["entry_points"], list)
        if s["method"] == "skip":
            assert s.get("reason"), s["id"]
        else:
            assert s["entry_points"], s["id"]


def test_special_sources():
    by_id = {s["id"]: s for s in load("sources.yaml")["sources"]}
    assert by_id["objektvision"]["method"] == "browser-export"
    assert by_id["objektvision"]["export_file"]
    assert by_id["fastighetsbyran"]["method"] == "skip"


def test_rules_regexes_compile():
    rules = load("rules.yaml")
    for pattern in rules["regex"].values():
        re.compile(pattern)
    for entries in rules["flags"].values():
        for entry in entries:
            re.compile(entry["pattern"])
    assert rules["thresholds"]["include_kw"] == 130
    assert rules["normalise"] == {"default_voltage_v": 400, "cos_phi": 0.95}


def test_output_config():
    out = load("output.yaml")["output"]
    assert out["contact"]
    assert "sheet_url" in out
