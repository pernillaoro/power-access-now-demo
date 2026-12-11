"""Source registry and adapters against saved fixtures (task 14; Property 21). No network.

**Validates: Requirements 17.1–17.11**
"""
import json
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from src.adapters import build
from src.adapters.base import parse_detail_html
from src.adapters.bolagsplatsen import keep_listing
from src.adapters.lokalguiden import prefilter
from src.adapters.objektvision import MISSING_NOTE
from src.extract import extract_listing
from src.models import ListingRef, RawListing
from src.registry import load
from src.run import scan_source
from tests.fakes import DictFetcher

FIXTURES = Path(__file__).parent / "fixtures"
SOURCES = {s.id: s for s in load()}
INDUSTRIAL = ["Produktionslokal", "Lagerlokal", "Verkstad", "Logistiklokal", "Industri", "Övrig lokal", "Mark"]


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def run(source_id, pages, **kw):
    adapter = build(SOURCES[source_id], DictFetcher(pages, kw.pop("fail", ())), kw.pop("export", None))
    return adapter, scan_source(adapter, None, kw.pop("max_fetch", None), lambda _: None)


# -- registry ----------------------------------------------------------------------------

def test_every_non_skip_source_has_an_adapter():
    for source in SOURCES.values():
        if not source.skipped:
            assert build(source, DictFetcher({}), FIXTURES / "objektvision_export.csv")


def test_skip_sources_carry_reasons():
    assert all(s.reason for s in SOURCES.values() if s.skipped)


# -- sitemap -----------------------------------------------------------------------------

def test_sitemap_adapter_walks_index_and_reads_detail():
    pages = {
        "https://vasakronan.se/sitemap_index.xml": fixture("sitemap_index.xml"),
        "https://vasakronan.se/rental-object-sitemap.xml": fixture("sitemap_urlset.xml"),
        "https://vasakronan.se/lediga-lokaler/objekt/propellergatan-1/": fixture("sitemap_detail.html"),
    }
    adapter, result = run("vasakronan", pages)
    # The page-sitemap child is not followed (child_sitemap_pattern); non-listing locs are dropped.
    assert "https://vasakronan.se/page-sitemap.xml" not in adapter.fetcher.calls
    assert result.checked == 2 and result.scanned == "Partly"  # the second listing 404s
    [record] = result.records
    assert record.address == "Propellergatan 1"
    assert record.area_m2 == 4200
    assert record.kw_norm == 1053 and record.stated_connection == "1600 A"
    assert "Liknande lokaler" not in record.text and "9 999 A" not in record.text


def test_generic_detail_prefers_listing_jsonld_over_organisation():
    ref = ListingRef(source="sagax", url="https://www.sagaxlokaler.se/stockholm/hagersten/ABCDEFGHIJKLMNOP", kind="Rent")
    raw = parse_detail_html(fixture("jsonld_detail.html"), ref)
    assert raw.address == "Västberga Allé 60"
    assert raw.town == "Stockholm"
    assert str(raw.published) == "2026-11-02"


# -- list pages --------------------------------------------------------------------------

def test_anchor_list_adapter_uses_card_text():
    pages = {
        "https://www.catena.se/fastigheter/lediga-lokaler/": fixture("catena_list.html"),
        "https://www.catena.se/lediga-objekt/2507_flansbjersvagen-15-arlov":
            "<html><h1>Flansbjersvägen 15</h1><p>Lager med elanslutning 630 A.</p></html>",
    }
    adapter, result = run("catena", pages)
    refs = list(adapter.list())
    assert [r.card_area_m2 for r in refs] == [5854]
    [record] = result.records
    assert record.address == "Flansbjersvägen 15" and record.area_m2 == 5854 and record.kw_norm == 415


# -- Lokalguiden ---------------------------------------------------------------------------

def lokalguiden_pages():
    first = "https://www.lokalguiden.se/lediga-lokaler/?sort%5Blast_published_at%5D=desc&page=1"
    return {
        first: fixture("lokalguiden_list.html"),
        "https://www.lokalguiden.se/lokal/1-bultv%C3%A4gen-1": fixture("lokalguiden_single.html"),
    }


def test_lokalguiden_prefilter_and_detail():
    adapter, result = run("lokalguiden", lokalguiden_pages())
    # Card 2 is a 300 m² office: never fetched (Req 17.9).
    assert not any("kontor-litet" in c for c in adapter.fetcher.calls)
    [record] = result.records
    assert record.address == "Bultvägen 1" and record.town == "Åshammar"
    assert record.area_m2 == 11695 and str(record.published) == "2026-10-16"
    assert record.max_amps == 1250 and "transformer" in record.flags and "datacenter" in record.flags


@settings(max_examples=200)
@given(st.one_of(st.none(), st.integers(min_value=0, max_value=5000)),
       st.lists(st.sampled_from(INDUSTRIAL + ["Kontor", "Butik", "Restaurang"]), max_size=3))
def test_property_21_lokalguiden_prefilter(card_area, types):
    expected = (card_area is not None and card_area >= 1000) or any(t in INDUSTRIAL for t in types)
    assert prefilter(card_area, types, 1000, INDUSTRIAL) is expected


@settings(max_examples=200)
@given(st.booleans(), st.booleans(), st.booleans())
def test_property_21_bolagsplatsen_keep(power, flag, area):
    text = " ".join(
        part for part, on in (("Huvudsäkring 250 A.", power), ("Egen nätstation.", flag), ("Lokal om 900 m².", area)) if on
    ) or "Väletablerat café med trogna kunder."
    assert keep_listing(extract_listing_text(text)) is (power or flag or area)


def extract_listing_text(text):
    return extract_listing(RawListing(source="bolagsplatsen", url="https://x.invalid/a-1", kind="Buy", text=text))


# -- Newsec --------------------------------------------------------------------------------

def test_newsec_json_without_contact_data():
    pages = {"https://ledigalokaler.newsec.se/api/vacant-premises/properties": fixture("newsec.json")}
    _, result = run("newsec", pages)
    assert result.scanned == "Yes" and result.checked == 2
    strong = next(r for r in result.records if r.kw_norm)
    assert strong.url == "https://ledigalokaler.newsec.se/property/5Q8DEMO"
    assert strong.address == "Kabelvägen 4" and strong.town == "Sundsvall"
    assert strong.kw_norm == 800 and strong.area_m2 == 6500
    blob = json.dumps([r.to_dict() for r in result.records], ensure_ascii=False)
    assert "Testsson" not in blob and "@newsec" not in blob and "+4670" not in blob


# -- Objektvision ----------------------------------------------------------------------------

def test_objektvision_reads_export_without_network():
    adapter, result = run("objektvision", {}, export=FIXTURES / "objektvision_export.csv")
    assert adapter.fetcher.calls == []
    assert result.scanned == "Yes" and result.checked == 14
    esbo = next(r for r in result.records if r.address == "Esbogatan 11")
    assert esbo.kw_norm == 150_000 and "datacenter" in esbo.flags


def test_objektvision_missing_export(tmp_path):
    _, result = run("objektvision", {}, export=tmp_path / "missing.csv")
    assert result.scanned == "No" and MISSING_NOTE in "; ".join(result.notes)


# -- error isolation -------------------------------------------------------------------------

def test_adapter_error_is_recorded_not_raised():
    pages = lokalguiden_pages()
    first = next(iter(pages))
    _, result = run("lokalguiden", pages, fail={first})
    assert result.scanned == "No"
    assert any("adapter error: RuntimeError" in n for n in result.notes)
