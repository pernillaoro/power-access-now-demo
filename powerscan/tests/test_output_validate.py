"""Output_Writer, Discovery, Validator and Run_Reporter (tasks 17–20; Properties 20, 23, 24).

**Validates: Requirements 1.1–1.5, 3.1–3.14, 4.1, 16.1–16.5, 20.1–20.7, 21.1–21.3**
"""
from datetime import date

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from openpyxl import load_workbook

from src import discovery
from src.models import MASTER_COLUMNS, MasterRow
from src.rank import rank
from src.report import summary
from src.validate import Finding, load_known_sites, regression, validate
from src.write_output import (
    COVERAGE_COLUMNS, CoverageRow, master_cells, new_rows, read_csv, write_all, write_csv,
)

RUN = date(2026, 12, 5)
HEADER = (
    "Rank,Priority,Connection kW (normalised),Stated connection,Basis,Power flags,Address,"
    "Town / area,Size m²,Rent / Buy,Source(s),Link,Power text from listing,First seen,Published\r\n"
)


def row(**kw):
    base = dict(priority="P1 (≥500 kW)", kw_norm=1053, stated_connection="1600 A",
                basis="Amps → kW at 400 V, cos φ 0.95", address="Kantyxegatan 2", town="Fosie, Malmö",
                size_m2=29558, kind="Rent", sources=["Objektvision"], link="https://x.invalid/1",
                power_text="Strömkapacitet 1 600 A.", first_seen=RUN)
    base.update(kw)
    return MasterRow(**base)


def coverage(n=2):
    return [CoverageRow(i + 1, f"S{i}", "Yes", 3, 1, "method sitemap") for i in range(n)]


# -- writer ------------------------------------------------------------------------------

def test_files_header_bom_and_xlsx_format(tmp_path):
    rows = rank([row(), row(address="Exportgatan 19", link="https://x.invalid/2", kw_norm=823,
                         stated_connection="1250 A", power_text="Elkapacitet 1 250 A", first_seen=date(2026, 11, 1))])
    files = write_all(tmp_path, rows, coverage(), MASTER_COLUMNS, RUN)
    raw = files.latest_csv.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf" + HEADER.encode("utf-8"))
    book = load_workbook(files.xlsx)
    assert book.sheetnames == ["Master", "Coverage"]
    master = book["Master"]
    assert [c.value for c in master[1]] == list(MASTER_COLUMNS)
    assert all(c.font.bold and c.fill.start_color.rgb.endswith("F3F3F3") for c in master[1])
    assert master.freeze_panes == "C2"
    assert [c.value for c in book["Coverage"][1]] == list(COVERAGE_COLUMNS)
    _, new = read_csv(files.new_csv)
    assert [r[6] for r in new] == ["Kantyxegatan 2"]


def test_listings_checked_dash_and_scrubbed_notes():
    cells = CoverageRow(7, "Blocket", "No", None, 0, "skip; mail me at a@b.se").cells()
    assert cells[3] == "—" and "@" not in cells[5]


MASTER_ROWS = st.lists(st.builds(
    MasterRow,
    rank=st.integers(1, 9999),
    priority=st.sampled_from(["P1 (≥500 kW)", "Unknown – ranked by size"]),
    kw_norm=st.one_of(st.none(), st.integers(50, 200000).map(float), st.sampled_from([2.5, 1052.75])),
    stated_connection=st.one_of(st.none(), st.sampled_from(["800 A", "2.4 MW"])),
    address=st.text(alphabet="abcåäö ,\"\n-1", max_size=20),
    town=st.text(alphabet="Malmö, ", max_size=12),
    size_m2=st.one_of(st.none(), st.integers(10, 1_000_000)),
    kind=st.sampled_from(["Rent", "Buy", "Buy (land)"]),
    sources=st.lists(st.sampled_from(["Lokalguiden", "Objektvision"]), unique=True, min_size=1),
    link=st.just("https://x.invalid/a"),
    first_seen=st.dates(min_value=date(2026, 1, 1), max_value=date(2027, 1, 1)),
    published=st.one_of(st.none(), st.dates(min_value=date(2020, 1, 1), max_value=date(2027, 1, 1))),
), max_size=8)


@settings(max_examples=200, deadline=None)
@given(MASTER_ROWS)
def test_property_24_csv_round_trip(tmp_path_factory, rows):
    path = tmp_path_factory.mktemp("csv") / "m.csv"
    cells = [master_cells(r, MASTER_COLUMNS) for r in rows]
    write_csv(path, MASTER_COLUMNS, cells)
    header, back = read_csv(path)
    assert header == list(MASTER_COLUMNS)
    assert back == [["" if c is None else str(c) for c in r] for r in cells]
    for r in back:
        assert r[13] == "" or len(r[13]) == 10  # YYYY-MM-DD
        assert "," not in r[2] and " " not in r[2]  # "." decimals, no thousands separators


@settings(max_examples=200)
@given(st.lists(st.dates(min_value=date(2026, 12, 1), max_value=date(2026, 12, 9)), max_size=10),
       st.dates(min_value=date(2026, 12, 1), max_value=date(2026, 12, 9)))
def test_property_20_new_today(dates, run_date):
    rows = [row(first_seen=d, link=f"https://x.invalid/{i}") for i, d in enumerate(dates)]
    assert [r.link for r in new_rows(rows, run_date)] == [r.link for r in rows if r.first_seen == run_date]


# -- discovery ---------------------------------------------------------------------------

def test_discovery_defaults_and_rule_document():
    result = discovery.run()
    assert result.master_schema == list(MASTER_COLUMNS)
    assert not result.mismatches
    assert any("prioritisation" in str(p).lower() for p in result.found["prioritisation"])


def test_discovery_adopts_existing_master(tmp_path):
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "master_2026-11-01.csv").write_text("Rank,Adress,Länk\r\n", encoding="utf-8-sig")
    result = discovery.run(tmp_path)
    assert result.master_schema == ["Rank", "Adress", "Länk"]
    text = discovery.render(result, "2026-12-05")
    assert "results/master_2026-11-01.csv" in text


def test_discovery_stops_on_rule_mismatch(tmp_path):
    (tmp_path / "prioritisation-rule.md").write_text(
        "P = √3 × U × I × cos φ. Assume cos φ = 0.90. 1000 kW and above → Priority 1", encoding="utf-8")
    result = discovery.run(tmp_path)
    assert any("cos φ" in m for m in result.mismatches)
    assert any("P1 from kW" in m for m in result.mismatches)
    assert "Run stopped" in discovery.render(result, "2026-12-05")


# -- validator ---------------------------------------------------------------------------

def test_validator_passes_good_output(tmp_path):
    rows = rank([row()])
    files = write_all(tmp_path, rows, coverage(), MASTER_COLUMNS, RUN)
    findings = validate(rows, coverage(), MASTER_COLUMNS, 2, files.latest_csv, list(COVERAGE_COLUMNS))
    assert all(f.passed for f in findings), findings


@pytest.mark.parametrize("corrupt, check", [
    (lambda rows, cov: rows[0].__setattr__("rank", 5), "20.3"),
    (lambda rows, cov: rows[0].__setattr__("power_text", "Strömkapacitet hög"), "20.4"),
    (lambda rows, cov: (rows[0].__setattr__("kw_norm", None), rows[0].__setattr__("size_m2", 200)), "20.2"),
    (lambda rows, cov: cov.pop(), "20.5"),
])
def test_validator_catches_corruption(corrupt, check):
    rows, cov = rank([row()]), coverage()
    corrupt(rows, cov)
    failed = [f.check for f in validate(rows, cov, MASTER_COLUMNS, 2) if not f.passed]
    assert any(c.startswith(check) for c in failed)


def test_validator_catches_header_change(tmp_path):
    path = tmp_path / "m.csv"
    write_csv(path, [c.lower() for c in MASTER_COLUMNS], [])
    failed = [f.check for f in validate([], coverage(), MASTER_COLUMNS, 2, path) if not f.passed]
    assert failed == ["20.1 Master header byte-identical"]


# -- regression (Property 23) -----------------------------------------------------------

SITES = load_known_sites()


@settings(max_examples=200)
@given(st.lists(st.sampled_from(["present", "removed", "missing"]), min_size=len(SITES), max_size=len(SITES)))
def test_property_23_regression_threshold(fate):
    rows = [row(address=s["address"]) for s, f in zip(SITES, fate) if f == "present"]
    state = {f"x|{i}": {"removed": "2026-12-01", "record": {"address": s["address"]}}
             for i, (s, f) in enumerate(zip(SITES, fate)) if f == "removed"}
    result = regression(rows, state, SITES)
    missing = [s["address"] for s, f in zip(SITES, fate) if f == "missing"]
    assert [m.split(",")[0] for m in result.missing] == missing
    assert result.fired is (len(missing) / len(SITES) > 0.30)


def test_known_sites_fixture_has_the_ten_brief_sites():
    assert len(SITES) == 10 and SITES[0]["address"] == "Esbogatan 11"


# -- report ------------------------------------------------------------------------------

def test_summary_lists_new_strong_first_and_problems():
    rows = rank([row(), row(address="Andesitgatan 8", link="https://x.invalid/9", kw_norm=3751,
                            stated_connection="5700 A", power_flags=["check figure"])])
    cov = [CoverageRow(1, "Objektvision", "No", None, 0, "browser export missing"),
           CoverageRow(2, "Lokalguiden", "Yes", 10, 1, "method list-pages")]
    text = summary(rows, cov, RUN, [Finding("20.3 Rank 1..N and sort order", False, "x")])
    assert text.index("New P1/P2") < text.index("Totals")
    assert "Objektvision (No): browser export missing" in text
    assert "Lokalguiden (Yes)" not in text
    assert "Rank 1: Andesitgatan 8" in text
    assert "**Run failed:** 20.3" in text


def test_discovery_skips_energyads_listing_import_files(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "master_listings.csv").write_text("url,text,source,address,city\r\n", encoding="utf-8")
    (tmp_path / "data" / "master_overrides.csv").write_text("url,address,town,exclude,reason\r\n", encoding="utf-8")
    assert discovery.run(tmp_path).master_schema == list(MASTER_COLUMNS)
