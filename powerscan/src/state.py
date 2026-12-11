"""State_Store (Requirement 15): first-seen dates, change hashes and removals.

`state/seen.json` maps `<source>|<url>` to an entry:

    {"first_seen": "YYYY-MM-DD", "last_seen": "YYYY-MM-DD", "hash": "<sha1>",
     "missed_runs": 0, "removed": null | "YYYY-MM-DD", "record": {...Normalised...}}

The transition functions are pure; only `load` and `save` touch the disk.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from src.models import Normalised
from src.rules import threshold

State = dict[str, dict[str, Any]]


def record_hash(record: Normalised) -> str:
    """SHA-1 of the extracted fields; `first_seen` is excluded so it never changes the hash."""
    data = record.to_dict()
    data.pop("first_seen", None)
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def load(path: Path) -> State:
    """Read the state file; a missing file is an empty state."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save(state: State, path: Path) -> None:
    """Write atomically: temp file in the same folder, then rename over the old file (15.9)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".seen-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=1, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def source_of(key: str) -> str:
    return key.split("|", 1)[0]


def update(
    state: State,
    seen: Iterable[Normalised],
    fully_scanned: Iterable[str],
    run_date: date,
) -> State:
    """Return the new state after a run (Requirements 15.1–15.8). `state` is not modified.

    - Seen listings: new -> first_seen = last_seen = run date; known -> keep first_seen,
      set last_seen, reset missed_runs, clear `removed`, store the new record.
    - Unseen listings of a fully scanned source gain one missed run; at 3 they get
      `removed` = run date. Listings of other sources keep their counter.
    """
    today = run_date.isoformat()
    new: State = {key: dict(entry) for key, entry in state.items()}
    seen_keys: set[str] = set()
    for record in seen:
        key = record.key
        seen_keys.add(key)
        entry = new.get(key)
        first_seen = entry["first_seen"] if entry else today
        record.first_seen = date.fromisoformat(first_seen)
        new[key] = {
            "first_seen": first_seen,
            "last_seen": today,
            "hash": record_hash(record),
            "missed_runs": 0,
            "removed": None,
            "record": record.to_dict(),
        }
    scanned = set(fully_scanned)
    limit = threshold("remove_after_missed_runs")
    for key, entry in new.items():
        if key in seen_keys or entry.get("removed") or source_of(key) not in scanned:
            continue
        entry["missed_runs"] = entry.get("missed_runs", 0) + 1
        if entry["missed_runs"] >= limit:
            entry["removed"] = today
    return new


def active_records(state: State) -> list[Normalised]:
    """Stored records of every listing without a `removed` date (Requirement 15.7)."""
    records = []
    for key in sorted(state):
        entry = state[key]
        if entry.get("removed") or not entry.get("record"):
            continue
        record = Normalised.from_dict(entry["record"])
        record.first_seen = date.fromisoformat(entry["first_seen"])
        records.append(record)
    return records


def removed_keys(state: State) -> set[str]:
    return {key for key, entry in state.items() if entry.get("removed")}
