"""Discovery_Step (Requirement 1): find existing outputs and rules before a run."""
from __future__ import annotations

import csv
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from src.models import MASTER_COLUMNS
from src.registry import PACKAGE_ROOT
from src.rules import rules, threshold
from src.write_output import COVERAGE_COLUMNS

REPO_ROOT = PACKAGE_ROOT.parent
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".hypothesis", "dist"}
CATEGORIES = {
    "master": ["master*.csv", "master*.xlsx", "master*.json"],
    "coverage": ["coverage*.csv", "coverage*.xlsx", "coverage*.md"],
    "sources": ["sources*.csv", "sources*.xlsx", "sources*.yaml", "sources*.json"],
    "prioritisation": ["*prioriti*.md", "*prioriti*.docx"],
    "state": ["seen*.json"],
}


class DiscoveryError(RuntimeError):
    """The run must stop (prioritisation document differs from config/rules.yaml)."""


@dataclass
class Discovery:
    found: dict[str, list[Path]] = field(default_factory=dict)
    master_schema: list[str] = field(default_factory=lambda: list(MASTER_COLUMNS))
    master_schema_source: str = "default contract (brief §3)"
    coverage_schema: list[str] = field(default_factory=lambda: list(COVERAGE_COLUMNS))
    coverage_schema_source: str = "default contract (brief §3)"
    rule_checks: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)


def scan(root: Path) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {name: [] for name in CATEGORIES}
    files: list[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        files += [Path(folder) / n for n in names]
    for path in sorted(files):
        rel = path.relative_to(root)
        name = path.name.lower()
        for category, patterns in CATEGORIES.items():
            if any(fnmatch(name, p) for p in patterns):
                found[category].append(rel)
        if any(part in ("state", ".cache") for part in rel.parts[:-1]) and rel not in found["state"]:
            if not name.startswith(".") and path.suffix == ".json":
                found["state"].append(rel)
    return found


def _own_output(rel: Path) -> bool:
    """Files this pipeline wrote itself (output/ and the README's demo/ folder)."""
    return rel.parts[:2] in (("powerscan", "output"), ("powerscan", "demo")) or rel.parts[:1] in (("output",), ("demo",))


def header_of(path: Path) -> list[str] | None:
    """Header row (or keys) of a master/coverage file."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return next(csv.reader(handle), None)
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        sheet = book["Master"] if "Master" in book.sheetnames else book.active
        first = next(sheet.iter_rows(max_row=1, values_only=True), None)
        return [str(c) for c in first if c is not None] if first else None
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return list(data[0].keys())
    return None


def docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def check_prioritisation(text: str) -> tuple[list[str], list[str]]:
    """Compare the document's formula and thresholds with rules.yaml (Req 1.4).

    Returns (values that matched, values that differ). Values the document does not
    state are not compared.
    """
    expected = {
        "cos φ": float(rules()["normalise"]["cos_phi"]),
        "default voltage V": float(rules()["normalise"]["default_voltage_v"]),
        "P1 from kW": float(threshold("p1_kw")),
        "P3 below kW": float(threshold("p2_kw")),
    }
    patterns = {
        "cos φ": r"cos\s*φ\s*=\s*(\d+[.,]\d+)",
        "default voltage V": r"default to\s*(\d+)\s*V",
        "P1 from kW": r"(\d[\d,]*)\s*kW and above\s*→\s*Priority 1",
        "P3 below kW": r"Below\s*(\d[\d,]*)\s*kW\s*→\s*Priority 3",
    }
    ok, bad = [], []
    for name, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue
        value = float(match.group(1).replace(",", "") if name != "cos φ" else match.group(1).replace(",", "."))
        line = f"{name}: document {value:g}, rules.yaml {expected[name]:g}"
        (ok if value == expected[name] else bad).append(line)
    if re.search(r"√3|\\sqrt\{3\}|SQRT\(3\)", text) is None:
        bad.append("formula: document does not state √3 × U × I × cos φ")
    else:
        ok.append("formula: √3 × U × I × cos φ / 1000")
    return ok, bad


def run(root: Path = REPO_ROOT) -> Discovery:
    result = Discovery(found=scan(root))
    for rel in result.found["master"]:
        # EnergyAds' data/ holds database inputs (master_listings.csv, master_overrides.csv)
        # with their own contracts: not Master lists to adopt a schema from.
        if _own_output(rel) or rel.parts[:1] == ("data",):
            continue
        header = header_of(root / rel)
        if header:
            result.master_schema = header
            result.master_schema_source = rel.as_posix()
            break
    for rel in result.found["coverage"]:
        if _own_output(rel) or rel.suffix.lower() == ".md":
            continue
        header = header_of(root / rel)
        if header:
            result.coverage_schema = header
            result.coverage_schema_source = rel.as_posix()
            break
    for rel in result.found["prioritisation"]:
        path = root / rel
        text = docx_text(path) if path.suffix.lower() == ".docx" else path.read_text(encoding="utf-8")
        ok, bad = check_prioritisation(text)
        result.rule_checks += [f"{rel.as_posix()}: {line}" for line in ok]
        result.mismatches += [f"{rel.as_posix()}: {line}" for line in bad]
    return result


def render(result: Discovery, run_date: str) -> str:
    lines = [f"# Discovery ({run_date})", "", "Files found per category (paths relative to the repository root):", ""]
    for category, paths in result.found.items():
        lines.append(f"- **{category}**: " + (", ".join(f"`{p.as_posix()}`" for p in paths) if paths else "none"))
    lines += [
        "",
        f"Master schema adopted from: {result.master_schema_source}",
        "",
        "`" + "`, `".join(result.master_schema) + "`",
        "",
        f"Coverage schema adopted from: {result.coverage_schema_source}",
        "",
        "`" + "`, `".join(result.coverage_schema) + "`",
        "",
        "Prioritisation rule check against `config/rules.yaml`:",
        "",
    ]
    lines += [f"- matches: {c}" for c in result.rule_checks] or ["- no prioritisation document found"]
    lines += [f"- **differs**: {m}" for m in result.mismatches]
    if result.mismatches:
        lines += ["", "Run stopped: update `config/rules.yaml` to match the document, then run again."]
    return "\n".join(lines) + "\n"


def write(result: Discovery, path: Path, run_date: str) -> None:
    path.write_text(render(result, run_date), encoding="utf-8")
