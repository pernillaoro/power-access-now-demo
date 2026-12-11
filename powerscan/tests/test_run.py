"""Run_CLI orchestration and the final fixture run (tasks 21, 22). No network.

**Validates: Requirements 6.1–6.6, 17.3, 19.2, 19.6, 20.1–20.3, 21.1, 21.2**
"""
from pathlib import Path

import pytest

from src import run as run_module
from src.adapters import build
from src.registry import load
from src.write_output import read_csv
from tests.fakes import DictFetcher

FIXTURES = Path(__file__).parent / "fixtures"
EXPORT = FIXTURES / "objektvision_export.csv"
LOKALGUIDEN_PAGES = {
    "https://www.lokalguiden.se/lediga-lokaler/?sort%5Blast_published_at%5D=desc&page=1":
        (FIXTURES / "lokalguiden_list.html").read_text(encoding="utf-8"),
    "https://www.lokalguiden.se/lokal/1-bultv%C3%A4gen-1":
        (FIXTURES / "lokalguiden_single.html").read_text(encoding="utf-8"),
}


def go(tmp_path, *args, pages=None):
    fetcher = DictFetcher(pages or {})
    out = []
    code = run_module.main(
        [*args, "--out", str(tmp_path / "out"), "--state", str(tmp_path / "state" / "seen.json"),
         "--objektvision-export", str(EXPORT), "--run-date", "2026-12-05", "--no-spot-check"],
        fetcher=fetcher, discovery_file=tmp_path / "DISCOVERY.md", log=lambda _: None, echo=out.append,
    )
    return code, "".join(out), fetcher


def test_full_fixture_run_writes_outputs_and_passes_checks(tmp_path):
    code, text, fetcher = go(tmp_path, "--sources", "objektvision,lokalguiden", pages=LOKALGUIDEN_PAGES)
    assert code == 0, text
    out = tmp_path / "out"
    assert {p.name for p in out.iterdir()} == {
        "master_2026-12-05.xlsx", "master_latest.csv", "new_2026-12-05.csv", "summary_2026-12-05.md"}
    header, rows = read_csv(out / "master_latest.csv")
    assert rows[0][6] == "Esbogatan 11" and [r[0] for r in rows] == [str(i) for i in range(1, len(rows) + 1)]
    # Bultvägen 1 is on both sources and merges into one row.
    bult = [r for r in rows if r[6] == "Bultvägen 1"]
    assert len(bult) == 1 and bult[0][10] == "Lokalguiden, Objektvision"
    # Out-of-scope listings: 250 m² office, 400 m² workshop at 63 A (41 kW), charger-only lager.
    addresses = {r[6] for r in rows}
    assert "Storgatan 5" not in addresses and "Verkstadsgatan 3" not in addresses
    assert "Known top sites missing without removal: 0/10" in text
    assert "FAIL" not in text
    assert (tmp_path / "state" / "seen.json").exists()
    assert all("objektvision.se" not in c for c in fetcher.calls)  # never contacted
    assert "Industrivägen 4" in addresses  # 3 000 m² still in scope by size; charger kW ignored
    charger = next(r for r in rows if r[6] == "Industrivägen 4")
    assert charger[2] == "" and charger[1] == "Unknown – ranked by size"


def test_steps_run_in_order(tmp_path):
    go(tmp_path, "--sources", "objektvision")
    assert run_module.main.last_steps == [
        "discovery", "listing", "fetching", "extraction", "normalisation", "state update",
        "filtering", "de-duplication", "ranking", "output writing", "validation", "reporting"]


def test_sources_flag_marks_others_not_selected(tmp_path):
    _, text, fetcher = go(tmp_path, "--sources", "objektvision", "--dry-run")
    assert "not selected for this run (No): Lokalguiden" in text
    assert fetcher.calls == []


def test_dry_run_writes_nothing(tmp_path):
    code, text, _ = go(tmp_path, "--sources", "objektvision", "--dry-run")
    assert code == 0 and "(dry run)" in text
    assert not (tmp_path / "out").exists() and not (tmp_path / "state").exists()


def test_since_skips_older_listings(tmp_path):
    _, text, _ = go(tmp_path, "--sources", "objektvision", "--since", "2026-10-01", "--dry-run")
    assert "Rows on Master: 3" in text  # Kantyxegatan, Bultvägen, Industrivägen (Nov)
    assert "listings skipped by --since" in text


def test_max_per_source_caps_fetches(tmp_path):
    _, text, _ = go(tmp_path, "--sources", "objektvision", "--max-per-source", "2", "--dry-run")
    assert "Rows on Master: 2" in text and "stopped at --max-per-source 2" in text


@pytest.mark.parametrize("args", [["--since", "05/12/2026"], ["--max-per-source", "0"],
                                  ["--max-per-source", "x"], ["--sources", ","]])
def test_malformed_options_exit_non_zero(tmp_path, args, capsys):
    with pytest.raises(SystemExit) as exc:
        go(tmp_path, *args)
    assert exc.value.code != 0
    assert args[0] in capsys.readouterr().err


def test_unknown_source_exits_non_zero(tmp_path):
    code, _, _ = go(tmp_path, "--sources", "nosuchsite")
    assert code == 2


def test_skip_and_forbidden_sources_never_contacted(tmp_path):
    contacted = []

    def factory(config, fetcher, export):
        contacted.append(config.id)
        if config.id == "objektvision":
            return build(config, fetcher, export)
        raise AssertionError(f"{config.id} should not get an adapter in this run")

    sources = load()
    skip_ids = [s.id for s in sources if s.skipped]
    run_module.main(
        ["--sources", ",".join(skip_ids + ["objektvision"]), "--dry-run", "--objektvision-export", str(EXPORT),
         "--run-date", "2026-12-05"],
        adapter_factory=factory, fetcher=DictFetcher({}), discovery_file=tmp_path / "D.md",
        log=lambda _: None, echo=lambda _: None,
    )
    assert contacted == ["objektvision"]
