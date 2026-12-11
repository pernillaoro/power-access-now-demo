#!/usr/bin/env python3
"""
konkurs_watch.py - list Swedish companies that recently went into bankruptcy
(konkurs) or liquidation (likvidation), in one uniform output format.

Source
    Bolagsverket's open bulk file ("värdefulla datamängder", built with SCB):
    https://bolagsverket.se/apierochoppnadata/nedladdningsbarafiler.2517.html
    Attribute Bolagsverket and SCB when you reuse the data (the file itself
    states no licence; check the page above).

Usage
    # 1. download the bulk file from the page above (or pass its direct link)
    # With no --city / --postcode-prefix the whole country is covered.
    python konkurs_watch.py --file bolagsverket_bulkfil.txt --days 30
    # Optional geographic filters (repeatable, matched with OR):
    python konkurs_watch.py --url <direct-link-to-file> --days 14 --city Örnsköldsvik
    python konkurs_watch.py --file bolagsverket_bulkfil.txt --postcode-prefix 89 --postcode-prefix 87
    python konkurs_watch.py --file bolagsverket_bulkfil.txt --list-codes   # verify the code mapping

Outputs (in --out-dir)
    konkurs_events_<as-of-date>.jsonl   one JSON object per event
    konkurs_events_<as-of-date>.csv     same fields, flat (UTF-8 with BOM, opens in Excel)

Known limits - read these
    * The file is a snapshot of the CURRENT state. It has no history, so "recent"
      means "the procedure date in the file is within --days". The script keeps
      a small SQLite db of events it has already reported so it can flag what
      is new since your last run (is_new / first_seen).
    * Procedure code meaning is inferred from the pattern in the data
      (KK = konkurs, LI* = likvidation, suffix AVSL... = procedure ended;
      KKAV / LIAV = deregistered after bankruptcy / liquidation). Run
      --list-codes on the real file and adjust the maps below if they differ.
    * It is not stated whether the procedure date is the court decision date or
      the registration date. Treat it as "about when".
    * 'postadress' is the registered mailing address. Companies in liquidation
      often use a c/o address (lawyer, liquidator), so the --city/--postcode-prefix
      filter is approximate. Enrich with SCB's workplace address for accuracy.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import io
import itertools
import json
import re
import shutil
import sqlite3
import sys
import unicodedata
import urllib.request
import zipfile
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

SCHEMA_VERSION = "1.0"
SOURCE_NAME = "Bolagsverket/SCB open bulk file"
DOWNLOAD_PAGE = "https://bolagsverket.se/apierochoppnadata/nedladdningsbarafiler.2517.html"

# --- code maps (inferred from the data; verify with --list-codes) -------------
LEGAL_FORMS = {
    "AB-ORGFO": "Aktiebolag",
    "FAB-ORGFO": "Försäkringsaktiebolag",
    "BAB-ORGFO": "Bankaktiebolag",
    "TPAB-ORGFO": "Tjänstepensionsaktiebolag",
    "SE-ORGFO": "Europabolag (SE)",
}
EVENT_BANKRUPTCY = "BANKRUPTCY_DECLARED"
EVENT_LIQUIDATION = "LIQUIDATION_STARTED"
EVENT_DEREG_BANKRUPTCY = "DEREGISTERED_AFTER_BANKRUPTCY"
EVENT_DEREG_LIQUIDATION = "DEREGISTERED_AFTER_LIQUIDATION"

REQUIRED_COLUMNS = {
    "organisationsidentitet",
    "organisationsnamn",
    "organisationsform",
    "avregistreringsdatum",
    "avregistreringsorsak",
    "pagandeavvecklingselleromstruktureringsforfarande",
    "registreringsdatum",
    "verksamhetsbeskrivning",
    "postadress",
}

# Fixed output schema: every record has every field, in this order.
FIELDS = [
    "schema_version", "event_id", "event_type", "event_date",
    "procedure_status", "procedure_code",
    "org_number", "org_number_formatted", "name", "other_names",
    "legal_form_code", "legal_form",
    "registered_date", "deregistered_date", "deregistration_reason_code",
    "address_raw", "postal_code", "city", "business_description",
    "sni_code", "employee_size_class", "workplace_address", "municipality",  # reserved for enrichment
    "is_new", "first_seen",
    "source", "source_file", "extracted_at",
]

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
EMPTY_VALUES = {"", "null", "none", "nan"}
POSTAL_RE = re.compile(
    r"(?:(?P<city>(?:[A-ZÅÄÖÉÜ][A-ZÅÄÖÉÜ.\-]*\s+)*[A-ZÅÄÖÉÜ][A-ZÅÄÖÉÜ.\-]*)\s+)?"
    r"(?P<postal>\d{3}\s?\d{2})\s*$"
)


# --- small helpers ------------------------------------------------------------
def clean(value: Optional[str]) -> str:
    value = (value or "").strip()
    return "" if value.lower() in EMPTY_VALUES else value


def fold(text: str) -> str:
    """Lower-case and strip diacritics so 'ornskoldsvik' matches 'ÖRNSKÖLDSVIK'."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def parse_names(raw: str) -> tuple[str, list[str]]:
    """organisationsnamn looks like 'Name$FORETAGSNAMN-ORGNAM$2001-01-01|Other$TYPE$date[$note]'."""
    entries = []
    for part in raw.split("|"):
        fields = part.split("$")
        if fields[0].strip():
            kind = fields[1] if len(fields) > 1 else ""
            when = fields[2] if len(fields) > 2 else ""
            entries.append((fields[0].strip(), kind, when))
    if not entries:
        return "", []
    primary = [e for e in entries if e[1] == "FORETAGSNAMN-ORGNAM"]
    current = max(primary, key=lambda e: e[2]) if primary else entries[0]
    others = [e[0] for e in entries if e[0] != current[0]]
    return current[0], others


def parse_procedures(raw: str) -> list[tuple[str, Optional[str]]]:
    """pagandeAvvecklingsEllerOmstruktureringsforfarande looks like '|LI-AVOMFO$2001-05-17'."""
    out = []
    for part in raw.split("|"):
        part = part.strip()
        if not part:
            continue
        code, _, rest = part.partition("$")
        when = rest.split("$")[0].strip()
        out.append((code.strip(), when if DATE_RE.fullmatch(when) else None))
    return out


def classify_procedure(code: str) -> tuple[Optional[str], bool]:
    """Return (kind, ended). kind is BANKRUPTCY, LIQUIDATION or None (ignored)."""
    base, _, suffix = code.partition("-")
    ended = suffix.startswith("AVSL")
    if base == "KK":
        return "BANKRUPTCY", ended
    if base.startswith("LI"):
        return "LIQUIDATION", ended
    return None, ended


def parse_address(raw: str) -> tuple[str, str]:
    """Best-effort (postal_code, city).

    The bulk file uses 'street$c/o$CITY$POSTCODE$COUNTRY', e.g.
    'Box 7543$c/o Advokatbyrå$STOCKHOLM$10393$SE-LAND'. Free-text addresses
    such as 'Box 7435 STOCKHOLM 10391' are handled as a fallback.
    """
    parts = raw.split("$")
    if len(parts) >= 4:
        postal = re.sub(r"\s", "", parts[3])
        return (postal if postal.isdigit() else ""), parts[2].strip()
    m = POSTAL_RE.search(raw.strip())
    if not m:
        return "", ""
    return m.group("postal").replace(" ", ""), (m.group("city") or "").strip()


def format_orgnr(orgnr: str) -> str:
    digits = re.sub(r"\D", "", orgnr)
    return f"{digits[:6]}-{digits[6:]}" if len(digits) == 10 else orgnr


# --- file reading -------------------------------------------------------------
def sniff_encoding(opener) -> str:
    with opener() as fh:
        chunk = fh.read(1 << 18)
    if chunk.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    try:
        codecs.getincrementaldecoder("utf-8")().decode(chunk, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        return "latin-1"


@contextmanager
def open_text(path: Path, encoding: str):
    zf = None
    if zipfile.is_zipfile(path):
        zf = zipfile.ZipFile(path)
        members = [n for n in zf.namelist() if n.lower().endswith((".txt", ".csv"))]
        if not members:
            raise SystemExit(f"No .txt/.csv file inside {path}")
        member = members[0]
        opener = lambda: zf.open(member)  # noqa: E731
    else:
        opener = lambda: open(path, "rb")  # noqa: E731
    enc = sniff_encoding(opener) if encoding == "auto" else encoding
    text = io.TextIOWrapper(opener(), encoding=enc, errors="replace", newline="")
    try:
        yield text
    finally:
        text.close()
        if zf:
            zf.close()


def iter_rows(text) -> Iterator[dict]:
    header = text.readline()
    if not header:
        raise SystemExit("The file is empty.")
    delimiter = max(";\t,", key=header.count)
    reader = csv.DictReader(itertools.chain([header], text), delimiter=delimiter)
    reader.fieldnames = [f.strip().strip('"').lower() for f in (reader.fieldnames or [])]
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        raise SystemExit(
            f"Unexpected file layout. Missing columns: {sorted(missing)}\n"
            f"Found columns: {reader.fieldnames}\nDownload page: {DOWNLOAD_PAGE}"
        )
    yield from reader


def download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "konkurs-watch/1.0 (research prototype)"})
    print(f"Downloading {url} ...", file=sys.stderr)
    with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)
    return dest


# --- event extraction ---------------------------------------------------------
def extract_events(row: dict, cutoff: str, as_of: str, include_closed: bool) -> list[tuple]:
    """Return [(event_type, event_date, procedure_status, procedure_code), ...] inside the window."""
    events = []
    for code, when in parse_procedures(clean(row.get("pagandeavvecklingselleromstruktureringsforfarande"))):
        kind, ended = classify_procedure(code)
        if kind is None or ended or when is None or not (cutoff <= when <= as_of):
            continue
        etype = EVENT_BANKRUPTCY if kind == "BANKRUPTCY" else EVENT_LIQUIDATION
        events.append((etype, when, "ongoing", code))
    if include_closed:
        when = clean(row.get("avregistreringsdatum"))
        reason = clean(row.get("avregistreringsorsak"))
        if DATE_RE.fullmatch(when) and cutoff <= when <= as_of:
            if reason.startswith("KKAV"):
                events.append((EVENT_DEREG_BANKRUPTCY, when, "ended", reason))
            elif reason.startswith("LIAV"):
                events.append((EVENT_DEREG_LIQUIDATION, when, "ended", reason))
    return events


def geo_match(address_raw: str, postal: str, cities: list[str], prefixes: list[str]) -> bool:
    if not cities and not prefixes:
        return True
    if cities and any(c in fold(address_raw) for c in cities):
        return True
    return bool(prefixes and postal and any(postal.startswith(p) for p in prefixes))


def make_record(row: dict, event: tuple, postal: str, city: str, ctx: dict) -> dict:
    etype, when, status, code = event
    orgnr = re.sub(r"\D", "", clean(row.get("organisationsidentitet")))
    name, others = parse_names(clean(row.get("organisationsnamn")))
    form = clean(row.get("organisationsform"))
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": f"{orgnr}:{etype}:{when}",
        "event_type": etype,
        "event_date": when,
        "procedure_status": status,
        "procedure_code": code,
        "org_number": orgnr,
        "org_number_formatted": format_orgnr(orgnr),
        "name": name,
        "other_names": others,
        "legal_form_code": form or None,
        "legal_form": LEGAL_FORMS.get(form),
        "registered_date": clean(row.get("registreringsdatum")) or None,
        "deregistered_date": clean(row.get("avregistreringsdatum")) or None,
        "deregistration_reason_code": clean(row.get("avregistreringsorsak")) or None,
        "address_raw": clean(row.get("postadress")) or None,
        "postal_code": postal or None,
        "city": city or None,
        "business_description": clean(row.get("verksamhetsbeskrivning")) or None,
        "sni_code": None,
        "employee_size_class": None,
        "workplace_address": None,
        "municipality": None,
        "is_new": None,
        "first_seen": None,
        "source": SOURCE_NAME,
        "source_file": ctx["source_file"],
        "extracted_at": ctx["extracted_at"],
    }


# --- history (what is new since the last run) ---------------------------------
def mark_new(db_path: Path, records: list[dict], run_date: str) -> int:
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE IF NOT EXISTS seen ("
        "event_id TEXT PRIMARY KEY, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL)"
    )
    new = 0
    for rec in records:
        hit = con.execute("SELECT first_seen FROM seen WHERE event_id = ?", (rec["event_id"],)).fetchone()
        if hit is None:
            con.execute("INSERT INTO seen VALUES (?, ?, ?)", (rec["event_id"], run_date, run_date))
            rec["is_new"], rec["first_seen"] = True, run_date
            new += 1
        else:
            con.execute("UPDATE seen SET last_seen = ? WHERE event_id = ?", (run_date, rec["event_id"]))
            rec["is_new"], rec["first_seen"] = False, hit[0]
    con.commit()
    con.close()
    return new


# --- output -------------------------------------------------------------------
def write_outputs(records: list[dict], out_dir: Path, as_of: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / f"konkurs_events_{as_of}.jsonl"
    csv_path = out_dir / f"konkurs_events_{as_of}.csv"
    with open(jsonl_path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps({k: rec[k] for k in FIELDS}, ensure_ascii=False) + "\n")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(FIELDS)
        for rec in records:
            row = []
            for key in FIELDS:
                v = rec[key]
                if isinstance(v, list):
                    v = " | ".join(v)
                elif isinstance(v, bool):
                    v = "true" if v else "false"
                row.append("" if v is None else v)
            writer.writerow(row)
    return jsonl_path, csv_path


def list_codes(path: Path, encoding: str) -> None:
    procs, reasons, forms = Counter(), Counter(), Counter()
    with open_text(path, encoding) as text:
        for row in iter_rows(text):
            for code, _ in parse_procedures(clean(row.get("pagandeavvecklingselleromstruktureringsforfarande"))):
                procs[code] += 1
            reasons[clean(row.get("avregistreringsorsak")) or "(none)"] += 1
            forms[clean(row.get("organisationsform")) or "(none)"] += 1
    for title, counter in (("Procedure codes", procs), ("Deregistration reasons", reasons), ("Legal forms", forms)):
        print(f"\n{title}")
        for code, n in counter.most_common():
            print(f"  {n:>9,}  {code}")


# --- main ---------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="List recently bankrupt / liquidated Swedish companies.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", type=Path, help="local bulk file (.txt/.csv or a .zip containing one)")
    src.add_argument("--url", help=f"direct download link (find it on {DOWNLOAD_PAGE})")
    ap.add_argument("--days", type=int, default=30, help="look back this many days (default 30)")
    ap.add_argument("--as-of", default=None, help="treat this date (YYYY-MM-DD) as today")
    ap.add_argument("--city", action="append", default=[],
                    help="optional: keep addresses containing this city (repeatable; default: all of Sweden)")
    ap.add_argument("--postcode-prefix", action="append", default=[],
                    help="optional: keep postcodes starting with this (repeatable; default: all of Sweden)")
    ap.add_argument("--include-closed", action="store_true",
                    help="also report companies deregistered after bankruptcy/liquidation in the window")
    ap.add_argument("--out-dir", type=Path, default=Path("out"))
    ap.add_argument("--db", type=Path, default=Path("konkurs_watch.db"), help="history db (default konkurs_watch.db)")
    ap.add_argument("--no-db", action="store_true", help="do not track what is new since the last run")
    ap.add_argument("--only-new", action="store_true", help="output only events not reported in earlier runs")
    ap.add_argument("--encoding", default="auto", help="auto (default), utf-8, latin-1, ...")
    ap.add_argument("--list-codes", action="store_true", help="print every code in the file and exit")
    args = ap.parse_args()

    csv.field_size_limit(10**8)
    path = args.file or download(args.url, Path("data") / "bolagsverket_bulkfil.download")
    if not path.exists():
        raise SystemExit(f"File not found: {path}\nGet it from {DOWNLOAD_PAGE}")
    if args.list_codes:
        list_codes(path, args.encoding)
        return 0

    as_of_date = date.fromisoformat(args.as_of) if args.as_of else date.today()
    as_of = as_of_date.isoformat()
    cutoff = (as_of_date - timedelta(days=args.days)).isoformat()
    ctx = {
        "source_file": path.name,
        "extracted_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    cities = [fold(c) for c in args.city]

    scanned = 0
    records: list[dict] = []
    with open_text(path, args.encoding) as text:
        for row in iter_rows(text):
            scanned += 1
            if scanned % 500_000 == 0:
                print(f"  scanned {scanned:,} rows ...", file=sys.stderr)
            events = extract_events(row, cutoff, as_of, args.include_closed)
            if not events:
                continue
            address_raw = clean(row.get("postadress"))
            postal, city = parse_address(address_raw)
            if not geo_match(address_raw, postal, cities, args.postcode_prefix):
                continue
            records.extend(make_record(row, ev, postal, city, ctx) for ev in events)

    records.sort(key=lambda r: (r["event_date"], r["name"]), reverse=True)
    new_count = None
    if not args.no_db:
        new_count = mark_new(args.db, records, as_of)
        if args.only_new:
            records = [r for r in records if r["is_new"]]

    jsonl_path, csv_path = write_outputs(records, args.out_dir, as_of)

    by_type = Counter(r["event_type"] for r in records)
    filters = [f"city={c}" for c in args.city] + [f"postcode={p}*" for p in args.postcode_prefix]
    area = ", ".join(filters) if filters else "all of Sweden"
    print(f"\nScanned {scanned:,} rows | window {cutoff} .. {as_of} | area: {area} | {len(records)} events",
          file=sys.stderr)
    for etype, n in sorted(by_type.items()):
        print(f"  {n:>6}  {etype}", file=sys.stderr)
    if new_count is not None:
        print(f"  {new_count:>6}  new since earlier runs ({args.db})", file=sys.stderr)
    for r in records[:10]:
        print(f"  {r['event_date']}  {r['event_type']:<30} {r['org_number_formatted']}  {r['name']}  [{r['city'] or '?'}]",
              file=sys.stderr)
    print(f"\nWrote {jsonl_path}\nWrote {csv_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
