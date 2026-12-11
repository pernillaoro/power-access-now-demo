"""Output_Writer and Sheet_Writer (Requirements 3, 4, 5, 11.5, 11.6, 16.1, 19.4, 19.5)."""
from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from src.compliance import evidence, scrub
from src.models import MASTER_COLUMNS, MasterRow
from src.rules import rules

COVERAGE_COLUMNS: tuple[str, ...] = ("Priority", "Source", "Scanned", "Listings checked", "On Master", "Notes")
POWER_MENTIONED = "power mentioned"
POWER_MENTIONED_LABEL = "power mentioned (no figure)"
HEADER_FILL = "F3F3F3"


@dataclass
class CoverageRow:
    priority: int
    source: str
    scanned: str  # Yes | Partly | No
    listings_checked: int | None
    on_master: int
    notes: str

    def cells(self) -> list[Any]:
        checked = self.listings_checked if self.listings_checked else "—"
        return [self.priority, self.source, self.scanned, checked, self.on_master, scrub(self.notes)]


# -- cell rendering -------------------------------------------------------------------

def render_flags(flags: Iterable[str], has_kw: bool) -> str:
    """`Power flags` in canonical order; `power mentioned` only without a figure (11.5, 11.6)."""
    present = set(flags)
    labels = []
    for label in rules()["flag_order"]:
        if label == POWER_MENTIONED_LABEL:
            if POWER_MENTIONED in present and not has_kw:
                labels.append(label)
        elif label in present:
            labels.append(label)
    return ", ".join(labels)


def format_number(value: float | None) -> str | int | float:
    """`.` decimals, no thousands separators, no trailing `.0` (Req 3.5)."""
    if value is None:
        return ""
    value = float(value)
    return int(value) if value.is_integer() else round(value, 3)


def _date(value: date | None) -> str:
    return value.isoformat() if value else ""


def master_values(row: MasterRow) -> dict[str, Any]:
    """Cell values keyed by the default Master column names (Requirement 3.3)."""
    return {
        "Rank": row.rank,
        "Priority": row.priority,
        "Connection kW (normalised)": format_number(row.kw_norm),
        "Stated connection": row.stated_connection or "",
        "Basis": row.basis or "",
        "Power flags": render_flags(row.power_flags, row.kw_norm is not None),
        "Address": scrub(row.address),
        "Town / area": scrub(row.town),
        "Size m²": int(row.size_m2) if row.size_m2 is not None else "",
        "Rent / Buy": row.kind,
        "Source(s)": ", ".join(sorted(row.sources, key=str.casefold)),
        "Link": row.link,
        "Power text from listing": evidence(row.power_text),
        "First seen": _date(row.first_seen),
        "Published": _date(row.published),
    }


def master_cells(row: MasterRow, schema: Sequence[str]) -> list[Any]:
    """Values in `schema` order; columns the pipeline does not produce stay blank."""
    values = master_values(row)
    return [values.get(column, "") for column in schema]


# -- files ----------------------------------------------------------------------------

def csv_text(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for cells in rows:
        writer.writerow(["" if c is None else c for c in cells])
    return buffer.getvalue()


def write_csv(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    """UTF-8 with BOM so Excel reads å/ä/ö (Req 3.4)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xef\xbb\xbf" + csv_text(header, rows).encode("utf-8"))


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        return header, [row for row in reader]


def _style_sheet(sheet, freeze: str | None) -> None:
    from openpyxl.styles import Font, PatternFill

    fill = PatternFill(fill_type="solid", start_color=HEADER_FILL, end_color=HEADER_FILL)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
    if freeze:
        sheet.freeze_panes = freeze


def write_xlsx(path: Path, schema: Sequence[str], master: list[list[Any]], coverage: list[list[Any]]) -> None:
    """Two sheets, `Master` and `Coverage`; bold grey header; Master frozen at C2 (3.13, 3.14)."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Master"
    sheet.append(list(schema))
    for cells in master:
        sheet.append(cells)
    _style_sheet(sheet, "C2")
    widths = {"Address": 28, "Town / area": 24, "Link": 40, "Power text from listing": 60, "Priority": 22}
    for index, column in enumerate(schema, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = widths.get(column, 16)
    cov = workbook.create_sheet("Coverage")
    cov.append(list(COVERAGE_COLUMNS))
    for cells in coverage:
        cov.append(cells)
    _style_sheet(cov, "A2")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)


@dataclass
class WrittenFiles:
    xlsx: Path
    latest_csv: Path
    new_csv: Path


def write_all(
    out_dir: Path,
    rows: list[MasterRow],
    coverage: list[CoverageRow],
    schema: Sequence[str],
    run_date: date,
) -> WrittenFiles:
    """Write master_<date>.xlsx, master_latest.csv and new_<date>.csv (Req 3, 4, 16.1)."""
    master = [master_cells(r, schema) for r in rows]
    cov = [c.cells() for c in coverage]
    files = WrittenFiles(
        xlsx=out_dir / f"master_{run_date.isoformat()}.xlsx",
        latest_csv=out_dir / "master_latest.csv",
        new_csv=out_dir / f"new_{run_date.isoformat()}.csv",
    )
    write_xlsx(files.xlsx, schema, master, cov)
    write_csv(files.latest_csv, schema, master)
    write_csv(files.new_csv, schema, [master_cells(r, schema) for r in new_rows(rows, run_date)])
    return files


def new_rows(rows: Iterable[MasterRow], run_date: date) -> list[MasterRow]:
    """Master_Rows first seen on the run date (Requirement 16.1)."""
    return [r for r in rows if r.first_seen == run_date]


# -- optional online spreadsheet (Requirement 5) -------------------------------------

def write_sheet(sheet_url: str, schema: Sequence[str], rows: list[MasterRow], coverage: list[CoverageRow]) -> None:
    """Replace the `Master` and `Coverage` tabs of a Google Sheet; other tabs are untouched.

    Needs the optional `gspread` package and a service-account file named by the
    GOOGLE_APPLICATION_CREDENTIALS environment variable. Errors propagate so the
    caller can report them (Req 5.3).
    """
    import gspread  # optional dependency

    client = gspread.service_account()
    book = client.open_by_url(sheet_url)
    tabs = {
        "Master": [list(schema)] + [[str(c) for c in master_cells(r, schema)] for r in rows],
        "Coverage": [list(COVERAGE_COLUMNS)] + [[str(c) for c in cov.cells()] for cov in coverage],
    }
    existing = {ws.title: ws for ws in book.worksheets()}
    for title, values in tabs.items():
        sheet = existing.get(title) or book.add_worksheet(title=title, rows=len(values), cols=len(values[0]))
        sheet.clear()
        sheet.update(values, "A1")
