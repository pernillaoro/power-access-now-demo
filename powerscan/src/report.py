"""Run_Reporter (Requirement 16.2–16.6): the run summary printed and saved per run."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from src.models import MasterRow
from src.validate import Finding, Regression
from src.write_output import CoverageRow, new_rows

NOT_SELECTED = "not selected for this run"


def _is(row: MasterRow, band: str) -> bool:
    return row.priority.startswith(band)


def _size(row: MasterRow) -> str:
    return f"{row.size_m2} m²" if row.size_m2 is not None else "—"


def summary(
    rows: list[MasterRow],
    coverage: list[CoverageRow],
    run_date: date,
    findings: Sequence[Finding] = (),
    spot_checks: Sequence[Finding] = (),
    regression: Regression | None = None,
    extra: Sequence[str] = (),
    dry_run: bool = False,
) -> str:
    new = new_rows(rows, run_date)
    new_strong = [r for r in new if _is(r, "P1") or _is(r, "P2")]
    lines = [f"# Property Power Scan – {run_date.isoformat()}" + (" (dry run)" if dry_run else ""), ""]

    if new_strong:
        lines += ["## New P1/P2 listings today", ""]
        lines += ["| Address | Town / area | Stated connection | Size | Link |", "|---|---|---|---|---|"]
        for r in new_strong[:10]:
            lines.append(f"| {r.address} | {r.town} | {r.stated_connection or ''} | {_size(r)} | {r.link} |")
        lines.append("")

    lines += [
        "## Totals",
        "",
        f"- Rows on Master: {len(rows)}",
        f"- New today: {len(new)}",
        f"- P1: {sum(_is(r, 'P1') for r in rows)} · P2: {sum(_is(r, 'P2') for r in rows)}",
        "",
        "## Sources skipped or degraded",
        "",
    ]
    degraded = [c for c in coverage if c.scanned != "Yes" and c.notes != NOT_SELECTED]
    not_selected = [c.source for c in coverage if c.notes == NOT_SELECTED]
    lines += [f"- {c.source} ({c.scanned}): {c.notes}" for c in degraded]
    if not_selected:
        lines.append(f"- {NOT_SELECTED} (No): " + ", ".join(not_selected))
    if not degraded and not not_selected:
        lines.append("- none")

    checks = [r for r in rows if "check figure" in r.power_flags]
    lines += ["", "## Rows flagged `check figure`", ""]
    lines += [f"- Rank {r.rank}: {r.address}, {r.town} – {r.stated_connection} – {r.link}" for r in checks] or ["- none"]

    lines += ["", "## Acceptance checks", ""]
    failed = [f for f in findings if not f.passed]
    for f in findings:
        lines.append(f"- {'PASS' if f.passed else 'FAIL'} {f.check}" + (f" – {f.detail}" if f.detail and not f.passed else ""))
    if failed:
        lines += ["", "**Run failed:** " + ", ".join(f.check for f in failed)]
    if spot_checks:
        lines += ["", "## Link spot-check (20.6)", ""]
        lines += [f"- {'OK' if f.passed else 'NOT FOUND'} {f.check[5:]} ({f.detail})" for f in spot_checks]

    if regression is not None:
        lines += ["", "## Regression against the 2026-12-05 manual run", ""]
        lines.append(
            f"- Known top sites missing without removal: {len(regression.missing)}/{regression.total}"
            f" ({regression.ratio:.0%})"
        )
        if regression.fired:
            lines.append("- **REGRESSION** (more than 30 % missing): " + "; ".join(regression.missing))
        elif regression.missing:
            lines.append("- Missing: " + "; ".join(regression.missing))
        if regression.removed:
            lines.append("- Removed at source: " + "; ".join(regression.removed))

    if extra:
        lines += ["", "## Notes", ""] + [f"- {e}" for e in extra]
    return "\n".join(lines) + "\n"
