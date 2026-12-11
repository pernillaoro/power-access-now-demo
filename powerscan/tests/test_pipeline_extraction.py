"""Checkpoint (task 7): clean + extract end-to-end on a saved Lokalguiden detail page.

The fixture `fixtures/lokalguiden_detail.html` puts larger or stronger figures in every
region outside the listing's own description: head/script/style/noscript, header/nav,
a sponsored banner before the "Visa alla bilder" start marker, image file names inside
the description region, a "similar listings" block, the "Missa inte dessa lokaler" list
after the end marker, the aside and the footer. The description itself states
1 800 m², 500 A, 350 kW and 0,6 MW, an "egen nätstation" and "strömkapacitet".

Requirements: 7.1–7.4, 8.1, 9.6, 10.7, 11.1.
"""
from pathlib import Path

import pytest
import yaml

from src.clean import between_markers, clean_html, strip_filenames
from src.extract import amps, area, flags, power, power_figure
from src.models import ListingRef, RawListing

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "lokalguiden_detail.html"
URL = "https://www.lokalguiden.se/lokal/lager-produktionslokal-exempelgatan-11-hisings-karra"
TITLE = "Lager- och produktionslokal"

# Block the Lokalguiden adapter marks as "similar/other listings" (Req 7.2).
DROP_BLOCKS = [".similar-premises"]


def _markers() -> tuple[str, str]:
    """Lokalguiden description markers from config/sources.yaml (Req 7.4)."""
    sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    entry = next(s for s in sources["sources"] if s["id"] == "lokalguiden")
    markers = entry["description_markers"]
    return markers["start"], markers["end"]


def _html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def _description(html: str, drop_blocks=DROP_BLOCKS, strip=True, markers=True) -> str:
    """Run the Text_Cleaner stages; flags switch single stages off to show they matter."""
    text = clean_html(html, drop_blocks)
    if strip:
        text = strip_filenames(text)
    if markers:
        text = between_markers(text, *_markers())
    return text


def _extract(text: str) -> dict:
    # No area in the slug, title, adapter field or card, so 8.1 falls through to the text.
    ref = ListingRef(source="lokalguiden", url=URL, kind="Rent")
    raw = RawListing(source="lokalguiden", url=URL, kind="Rent", title=TITLE, text=text)
    max_amps, amps_context, voltage = amps(text)
    kw, kw_context = power(text)
    return {
        "area": area(ref, raw),
        "amps": max_amps,
        "amps_context": amps_context,
        "voltage": voltage,
        "kw": kw,
        "kw_context": kw_context,
        "flags": flags(text),
    }


@pytest.fixture(scope="module")
def description() -> str:
    return _description(_html())


def test_cleaned_text_is_the_listing_description(description):
    assert description.startswith(
        "Beskrivning Välplanerad lager- och produktionslokal om 1 800 m² i Hisings Kärra."
    )
    assert "Tillträde enligt överenskommelse." in description
    # Nothing from outside the description survives (Req 7.1–7.4).
    for misleading in (
        "25 000 kvm", "20 MW", "Serverhall", "serverhall", "Datacenter", "10 000 kvm",
        "2 000 A", "Sponsrad", "9 000 kvm", "1 250 A", "högspänning", "12000kvm",
        "3000A", "8MW", "10kV", ".pdf", ".png", ".webp", ".jpg", "2 500 A",
        "transformatorstation", "12 MW", "20 kV", "Missa inte dessa lokaler",
        "4 000 A", "40 MW", "1 200 A", "mellanspänning", "30 000 kvm", "90 MW",
        "Aktivera JavaScript", "singlePremises",
    ):
        assert misleading not in description, misleading


def test_extraction_reads_description_values_only(description):
    got = _extract(description)
    assert got["area"] == 1800                      # first area in the description (8.1)
    assert got["amps"] == 500
    assert "strömkapacitet på 500 A" in got["amps_context"]  # ±60-char context (9.6)
    assert got["voltage"] is None
    assert got["kw"] == pytest.approx(600.0)        # largest of 350 kW and 0,6 MW (10.7)
    assert "0,6 MW" in got["kw_context"]
    assert power_figure(description).stated == "0.6 MW"
    # "Egen nätstation" -> transformer (11.1); "strömkapacitet" -> power mentioned.
    assert got["flags"] == ["transformer", "power mentioned"]


def test_boilerplate_never_reaches_text():
    # Req 7.1: head, script, style, noscript, header, nav, aside and footer are gone even
    # before the adapter blocks and markers are applied.
    text = clean_html(_html())
    for misleading in ("20 MW", "singlePremises", "Aktivera JavaScript", "10 000 kvm",
                       "Datacenter", "1 200 A", "mellanspänning", "90 MW"):
        assert misleading not in text, misleading


def test_image_filenames_would_mislead_without_strip():
    # Req 7.3: the gallery captions inside the description region carry 12000 kvm,
    # 3000 A, 8 MW, 10 kV and "Datahall".
    got = _extract(_description(_html(), strip=False))
    assert (got["area"], got["amps"], got["kw"]) == (12000, 3000, 8000.0)
    assert {"HV", "datacenter"} <= set(got["flags"])


def test_similar_listings_would_mislead_without_drop_block():
    # Req 7.2: the "Liknande lokaler" block carries 2 500 A, 12 MW, 20 kV and "Serverhall".
    got = _extract(_description(_html(), drop_blocks=None))
    assert (got["amps"], got["kw"]) == (2500, 12000.0)
    assert {"HV", "datacenter"} <= set(got["flags"])


def test_content_outside_markers_would_mislead_without_markers():
    # Req 7.4: the sponsored banner before "Visa alla bilder" (9 000 kvm, högspänning) and
    # the list after "Missa inte dessa lokaler" (4 000 A, 40 MW) are cut by the markers.
    got = _extract(_description(_html(), markers=False))
    assert (got["area"], got["amps"], got["kw"]) == (9000, 4000, 40000.0)
    assert "HV" in got["flags"]
