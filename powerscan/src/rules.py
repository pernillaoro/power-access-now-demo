"""Loader for config/rules.yaml, the single source of truth for regexes and thresholds.

Extractor, Normaliser, Inclusion_Filter and the tests all read rules through this
module so code and tests cannot drift apart.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

RULES_PATH = Path(__file__).resolve().parent.parent / "config" / "rules.yaml"


@lru_cache(maxsize=1)
def rules() -> dict[str, Any]:
    """Return the parsed rules.yaml (cached for the life of the process)."""
    return yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))


def threshold(name: str) -> Any:
    """Return `thresholds.<name>` from rules.yaml."""
    return rules()["thresholds"][name]


def window(name: str) -> int:
    """Return `windows.<name>` from rules.yaml."""
    return rules()["windows"][name]


@lru_cache(maxsize=None)
def regex(name: str, case_sensitive: bool = False) -> re.Pattern[str]:
    """Compile `regex.<name>` from rules.yaml.

    Patterns are case-insensitive unless `case_sensitive` is set, matching the
    convention documented at the top of rules.yaml.
    """
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rules()["regex"][name], flags)
