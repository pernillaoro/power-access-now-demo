"""Run_CLI (Requirement 6): `python -m src.run` from EnergyAds/powerscan/.

Order: discovery, listing, fetching, extraction, normalisation, state update, filtering,
de-duplication, ranking, output writing, validation, reporting.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

from src import discovery, registry, state as state_store
from src.adapters import Adapter, SourceUnavailable, build
from src.compliance import forbidden_reason
from src.dedupe import dedupe
from src.extract import extract_listing
from src.fetch import PoliteFetcher, SourceBlocked
from src.filter import include
from src.models import MasterRow, Normalised
from src.normalise import normalise
from src.rank import rank
from src.registry import PACKAGE_ROOT, SourceConfig
from src.report import NOT_SELECTED, summary
from src.validate import load_known_sites, regression, spot_check, validate
from src.write_output import COVERAGE_COLUMNS, CoverageRow, write_all, write_sheet

OUTPUT_CONFIG = PACKAGE_ROOT / "config" / "output.yaml"


def stockholm_today() -> date:
    """Run_Date in Europe/Stockholm; falls back to the local date without tz data."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Europe/Stockholm")).date()
    except Exception:
        return date.today()


# -- CLI parsing ------------------------------------------------------------------------

def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from None


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {number}")
    return number


def _source_list(value: str) -> list[str]:
    names = [v.strip() for v in value.split(",") if v.strip()]
    if not names:
        raise argparse.ArgumentTypeError("expected a comma-separated list of sources")
    return names


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m src.run", description=__doc__)
    ap.add_argument("--sources", type=_source_list, help="comma-separated source ids or names, e.g. lokalguiden,newsec")
    ap.add_argument("--since", type=_iso_date, help="skip listings published before YYYY-MM-DD")
    ap.add_argument("--dry-run", action="store_true", help="print the summary; write nothing under output/ or state/")
    ap.add_argument("--max-per-source", type=_positive_int, metavar="N", help="fetch at most N detail pages per source")
    ap.add_argument("--out", type=Path, default=PACKAGE_ROOT / "output", help="output folder (default output/)")
    ap.add_argument("--state", type=Path, default=PACKAGE_ROOT / "state" / "seen.json", help="state file")
    ap.add_argument("--objektvision-export", type=Path, help="browser export CSV (overrides config/sources.yaml)")
    ap.add_argument("--no-spot-check", action="store_true", help="skip the 5-link spot-check (20.6)")
    ap.add_argument("--run-date", type=_iso_date, help=argparse.SUPPRESS)
    return ap


# -- scanning ----------------------------------------------------------------------------

@dataclass
class SourceResult:
    config: SourceConfig
    scanned: str = "No"
    checked: int = 0
    records: list[Normalised] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def fully_scanned(self) -> bool:
        return self.scanned == "Yes"


def scan_source(adapter: Adapter, since: date | None, max_fetch: int | None, log: Callable[[str], None]) -> SourceResult:
    """List, fetch, extract and normalise one source; errors stay inside this source (17.11)."""
    result = SourceResult(adapter.config)
    error = None
    truncated = failed = since_skipped = 0
    if adapter.contacts_network and adapter.fetcher is not None and adapter.config.base_url:
        result.notes.append(adapter.fetcher.robots_note(adapter.config.base_url))
    elif not adapter.contacts_network:
        result.notes.append("robots.txt not read (site not contacted)")
    try:
        for ref in adapter.list():
            if since and ref.published and ref.published < since:
                since_skipped += 1
                continue
            if not adapter.should_fetch(ref):
                continue
            if max_fetch is not None and result.checked >= max_fetch:
                truncated = 1
                break
            raw = adapter.fetch(ref)
            result.checked += 1
            if raw is None:
                failed += 1
                continue
            if since and raw.published and raw.published < since:
                since_skipped += 1
                continue
            extracted = extract_listing(raw, ref)
            if adapter.keep(extracted):
                result.records.append(normalise(extracted))
    except (SourceBlocked, SourceUnavailable) as exc:
        error = str(exc)
    except Exception as exc:  # one broken adapter must not stop the run
        error = f"adapter error: {type(exc).__name__}: {exc}"
    log(f"  {adapter.config.name}: {result.checked} checked, {len(result.records)} records" + (f" ({error})" if error else ""))

    result.notes = [n for n in result.notes if n] + adapter.notes
    method = f"method {adapter.config.method}"
    if error:
        result.notes.append(error)
    if truncated:
        result.notes.append(f"stopped at --max-per-source {max_fetch}")
    if failed:
        result.notes.append(f"{failed} detail pages could not be read")
    if since_skipped:
        result.notes.append(f"{since_skipped} listings skipped by --since")
    if error and result.checked == 0:
        result.scanned = "No"
    elif error or truncated or failed or since_skipped:
        result.scanned = "Partly"
    else:
        result.scanned = "Yes"
    result.notes.insert(0, method)
    if adapter.config.notes and result.scanned != "Yes":
        result.notes.append(f"known gaps: {adapter.config.notes}")
    return result


def make_fetcher(config: dict) -> PoliteFetcher:
    output = config.get("output", {})
    fetch = config.get("fetch", {})
    # POWERSCAN_CONTACT (e.g. on the server) wins over config/output.yaml, so no address is committed.
    user_agent = output.get("user_agent", "property-power-scan/1.0 (+contact: {contact})").format(
        contact=os.environ.get("POWERSCAN_CONTACT") or output.get("contact", "unknown")
    )
    return PoliteFetcher(
        user_agent,
        min_interval_s=fetch.get("min_interval_s", 0.5),
        max_concurrent_per_host=fetch.get("max_concurrent_per_host", 5),
        timeout_s=fetch.get("timeout_s", 30),
        backoff_base_s=fetch.get("backoff_base_s", 2.0),
        max_refusals=fetch.get("max_refusals", 3),
    )


def coverage_rows(results: dict[str, SourceResult], sources: list[SourceConfig], rows: list[MasterRow]) -> list[CoverageRow]:
    out = []
    for source in sources:
        result = results[source.id]
        on_master = sum(source.name in r.sources for r in rows)
        out.append(CoverageRow(source.priority, source.name, result.scanned,
                               result.checked or None, on_master, "; ".join(result.notes)))
    return out


# -- orchestration -----------------------------------------------------------------------

def main(
    argv: Sequence[str] | None = None,
    *,
    adapter_factory: Callable[[SourceConfig, PoliteFetcher | None, Path | None], Adapter] = build,
    fetcher: PoliteFetcher | None = None,
    repo_root: Path = discovery.REPO_ROOT,
    discovery_file: Path = PACKAGE_ROOT / "DISCOVERY.md",
    log: Callable[[str], None] = lambda m: print(m, file=sys.stderr),
    echo: Callable[[str], None] = print,
) -> int:
    args = parser().parse_args(argv)
    run_date = args.run_date or stockholm_today()
    steps: list[str] = []

    # 1. Discovery (Requirement 1)
    steps.append("discovery")
    found = discovery.run(repo_root)
    discovery.write(found, discovery_file, run_date.isoformat())
    if found.mismatches:
        log("Prioritisation document differs from config/rules.yaml:\n  " + "\n  ".join(found.mismatches))
        log("Update config/rules.yaml and run again. See DISCOVERY.md.")
        return 2
    schema = found.master_schema

    sources = registry.load()
    try:
        selected = registry.select(sources, args.sources) if args.sources else {s.id for s in sources}
    except registry.RegistryError as exc:
        log(f"--sources: {exc}")
        return 2
    output_config = yaml.safe_load(OUTPUT_CONFIG.read_text(encoding="utf-8")) or {}

    # 2–5. Listing, fetching, extraction, normalisation per source (Requirements 7–12, 17–19)
    steps += ["listing", "fetching", "extraction", "normalisation"]
    results: dict[str, SourceResult] = {}
    runnable: list[Adapter] = []
    for source in sources:
        result = SourceResult(source)
        results[source.id] = result
        if source.id not in selected:
            result.notes = [NOT_SELECTED]
            continue
        if source.skipped:
            result.notes = [source.reason or "skip"]
            continue
        reason = forbidden_reason(source.raw, repo_root)
        if reason:
            result.notes = [reason]
            continue
        if fetcher is None and source.method != "browser-export":
            fetcher = make_fetcher(output_config)
        runnable.append(adapter_factory(source, fetcher, args.objektvision_export))

    log(f"Scanning {len(runnable)} source(s)…")
    with ThreadPoolExecutor(max_workers=max(1, min(6, len(runnable)))) as pool:
        futures = {a.config.id: pool.submit(scan_source, a, args.since, args.max_per_source, log) for a in runnable}
    for source_id, future in futures.items():
        results[source_id] = future.result()

    seen = [record for r in results.values() for record in r.records]
    fully_scanned = {sid for sid, r in results.items() if r.fully_scanned}

    # 6. State update (Requirement 15); first-seen dates feed the Master
    steps.append("state update")
    old_state = state_store.load(args.state)
    new_state = state_store.update(old_state, seen, fully_scanned, run_date)

    # 7–9. Filtering, de-duplication and ranking (Requirements 2, 13, 14)
    steps += ["filtering", "de-duplication", "ranking"]
    names = {s.id: s.name for s in sources}
    in_scope = [r for r in state_store.active_records(new_state) if include(r)]
    rows = rank(dedupe(in_scope, names))
    coverage = coverage_rows(results, sources, rows)

    # 10. Output (Requirements 3–5, 16.1)
    extra: list[str] = []
    written = None
    if not args.dry_run:
        steps.append("output writing")
        written = write_all(args.out, rows, coverage, schema, run_date)
        state_store.save(new_state, args.state)
        sheet_url = (output_config.get("output") or {}).get("sheet_url")
        if sheet_url:
            try:
                write_sheet(sheet_url, schema, rows, coverage)
                extra.append(f"Spreadsheet updated: {sheet_url}")
            except Exception as exc:
                extra.append(f"Spreadsheet write failed ({type(exc).__name__}: {exc}); local files kept")

    # 11. Validation (Requirements 20, 21)
    steps.append("validation")
    findings = validate(rows, coverage, schema, len(sources),
                        written.latest_csv if written else None, list(COVERAGE_COLUMNS))
    spots = []
    if not args.dry_run and not args.no_spot_check and fetcher is not None:
        spots = spot_check(rows, fetcher.get)
    reg = regression(rows, new_state, load_known_sites())

    # 12. Report (Requirement 16)
    steps.append("reporting")
    text = summary(rows, coverage, run_date, findings, spots, reg, extra, dry_run=args.dry_run)
    echo(text)
    if not args.dry_run:
        (args.out / f"summary_{run_date.isoformat()}.md").write_text(text, encoding="utf-8")
    main.last_steps = steps  # exposed for the orchestration test
    return 1 if any(not f.passed for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
