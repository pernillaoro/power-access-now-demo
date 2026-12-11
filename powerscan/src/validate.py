"""Validator (Requirements 20, 21): acceptance checks after each run."""
from __future__ import annotations

import random
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.compliance import evidence
from src.dedupe import address_key
from src.filter import include
from src.models import MasterRow
from src.rank import sort_key
from src.registry import PACKAGE_ROOT
from src.rules import threshold
from src.write_output import COVERAGE_COLUMNS, CoverageRow, csv_text, master_cells

KNOWN_TOP_SITES = PACKAGE_ROOT / "tests" / "fixtures" / "known_top_sites.yaml"


@dataclass
class Finding:
    check: str
    passed: bool
    detail: str = ""


@dataclass
class Regression:
    total: int
    missing: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        return len(self.missing) / self.total if self.total else 0.0

    @property
    def fired(self) -> bool:
        return self.ratio > threshold("regression_missing_ratio")


def _digits(text: str | None) -> str:
    return re.sub(r"[^\d]", "", text or "")


def figure_digits(stated: str | None) -> str:
    """Digits of the stated figure: `2.4 MW` -> `24`, `1600 A` -> `1600`."""
    match = re.search(r"\d[\d .,]*", stated or "")
    return _digits(match.group(0)) if match else ""


def figure_in_text(stated: str | None, text: str | None) -> bool:
    """Req 20.4: the stated figure's digits appear in the text after removing spaces."""
    digits = figure_digits(stated)
    if not digits:
        return False
    compact = re.sub(r"\s", "", text or "")
    compact = compact.replace(",", "").replace(".", "")
    return digits in compact


def check_headers(written_header: bytes | None, schema: Sequence[str], coverage_header: Sequence[str] | None) -> list[Finding]:
    expected = csv_text(schema, []).encode("utf-8")
    findings = [Finding("20.1 Master header byte-identical", written_header == expected,
                        "" if written_header == expected else f"got {written_header!r}")]
    if coverage_header is not None:
        ok = list(coverage_header) == list(COVERAGE_COLUMNS)
        findings.append(Finding("20.1 Coverage header identical", ok, "" if ok else f"got {coverage_header!r}"))
    return findings


def check_rows(rows: list[MasterRow], coverage: list[CoverageRow], registry_size: int) -> list[Finding]:
    findings = []
    outside = [r.address or r.link for r in rows if not include(r)]
    findings.append(Finding("20.2 every row meets an inclusion rule", not outside, "; ".join(outside[:5])))

    ranks = [r.rank for r in rows]
    dense = ranks == list(range(1, len(rows) + 1))
    ordered = all(sort_key(a) <= sort_key(b) for a, b in zip(rows, rows[1:]))
    findings.append(Finding("20.3 Rank 1..N and sort order", dense and ordered,
                            "" if dense and ordered else f"dense={dense} ordered={ordered}"))

    bad = []
    for r in rows:
        if r.kw_norm is None:
            continue
        if not (r.stated_connection and r.basis and r.power_text):
            bad.append(f"rank {r.rank}: missing stated/basis/text")
        elif not figure_in_text(r.stated_connection, evidence(r.power_text)):
            bad.append(f"rank {r.rank}: '{r.stated_connection}' not in power text")
    findings.append(Finding("20.4 figure rows have evidence", not bad, "; ".join(bad[:5])))

    ok = len(coverage) == registry_size and len({c.source for c in coverage}) == registry_size
    findings.append(Finding("20.5 one Coverage row per source", ok,
                            "" if ok else f"{len(coverage)} rows for {registry_size} sources"))
    return findings


def validate(
    rows: list[MasterRow],
    coverage: list[CoverageRow],
    schema: Sequence[str],
    registry_size: int,
    written_master_csv: Path | None = None,
    written_coverage_header: Sequence[str] | None = None,
) -> list[Finding]:
    """Checks 20.1–20.5. Without written files (dry run) the header is checked in memory."""
    if written_master_csv is not None:
        raw = written_master_csv.read_bytes()
        raw = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        header = raw.split(b"\r\n", 1)[0] + b"\r\n"
    else:
        header = csv_text(schema, []).encode("utf-8")
    return check_headers(header, schema, written_coverage_header) + check_rows(rows, coverage, registry_size)


# -- regression (Requirement 21) -------------------------------------------------------

def load_known_sites(path: Path = KNOWN_TOP_SITES) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sites"]


def regression(rows: list[MasterRow], state: dict[str, dict], sites: list[dict[str, Any]]) -> Regression:
    """Known top sites missing from Master whose listings have no `removed` date (21.2)."""
    on_master = {address_key(r.address) for r in rows}
    removed_keys = {
        address_key((entry.get("record") or {}).get("address"))
        for entry in state.values()
        if entry.get("removed")
    }
    result = Regression(total=len(sites))
    for site in sites:
        key = address_key(site["address"])
        label = f"{site['address']}, {site.get('town', '')}".rstrip(", ")
        if key in on_master:
            continue
        (result.removed if key in removed_keys else result.missing).append(label)
    return result


# -- link spot-check (Requirement 20.6) ----------------------------------------------

def spot_check(
    rows: list[MasterRow],
    get: Callable[[str], str | None],
    skip_hosts: Sequence[str] = ("objektvision.se",),
    count: int = 5,
    seed: int | None = None,
) -> list[Finding]:
    """Open `count` random P1/P2 links and confirm the stated figure is on the page."""
    candidates = [
        r for r in rows
        if r.priority.startswith(("P1", "P2")) and r.link.startswith("http")
        and not any(h in r.link for h in skip_hosts)
    ]
    picks = random.Random(seed).sample(candidates, min(count, len(candidates)))
    findings = []
    for row in picks:
        try:
            page = get(row.link)
        except Exception as exc:  # the spot-check never stops the run
            findings.append(Finding(f"20.6 {row.link}", False, f"fetch failed: {exc}"))
            continue
        ok = page is not None and figure_in_text(row.stated_connection, re.sub(r"<[^>]+>", " ", page))
        findings.append(Finding(f"20.6 {row.link}", ok, row.stated_connection or ""))
    return findings
