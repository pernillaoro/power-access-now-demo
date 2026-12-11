"""Compliance (Requirement 19): forbidden-source gating and personal-data scrubbing."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from src.rules import regex, window


def scrub(text: str | None, limit: int | None = None) -> str:
    """Remove e-mail addresses and phone numbers, collapse whitespace, cap the length.

    Used for every text field written to output (Req 19.4). `limit` defaults to no cap;
    `Power text from listing` passes 250 (Req 19.5).
    """
    if not text:
        return ""
    cleaned = regex("email").sub(" ", text)
    cleaned = regex("phone").sub(" ", cleaned)
    cleaned = " ".join(cleaned.split())
    if limit is not None and len(cleaned) > limit:
        cut = cleaned[:limit]
        space = cut.rfind(" ")
        cleaned = (cut[:space] if space > limit * 0.6 else cut).rstrip(" ,.;:")
    return cleaned


def evidence(text: str | None) -> str:
    """`Power text from listing`: scrubbed and at most 250 characters."""
    return scrub(text, window("evidence_max_chars"))


def permission_file(source: dict[str, Any], repo_root: Path) -> Path:
    rel = source.get("permission_file") or f"docs/permissions/{source['id']}.md"
    return repo_root / rel


def forbidden_reason(source: dict[str, Any], repo_root: Path) -> str | None:
    """Reason a source must not be scanned, or None (Requirements 19.2, 19.3).

    A source marked `forbidden` in the registry (robots.txt or terms forbid automated
    access) may only run when its written permission file exists.
    """
    if not source.get("forbidden"):
        return None
    if permission_file(source, repo_root).exists():
        return None
    return source.get("reason") or "robots.txt or site terms forbid automated access; no written permission on file"
