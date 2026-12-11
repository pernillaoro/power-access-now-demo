"""Source_Registry (Requirement 17.1–17.3): load config/sources.yaml."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
SOURCES_PATH = PACKAGE_ROOT / "config" / "sources.yaml"
METHODS = {"sitemap", "list-pages", "json-api", "keyword-search", "browser-export", "skip"}


@dataclass
class SourceConfig:
    id: str
    priority: int
    name: str
    kind: str
    method: str
    base_url: str | None
    entry_points: list[Any] = field(default_factory=list)
    notes: str = ""
    reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def skipped(self) -> bool:
        return self.method == "skip"

    def get(self, name: str, default: Any = None) -> Any:
        return self.raw.get(name, default)

    @property
    def default_kind(self) -> str:
        """Kind for a listing when the entry point does not say: `both` reads as Rent."""
        return "Rent" if self.kind == "both" else self.kind


class RegistryError(ValueError):
    pass


def load(path: Path = SOURCES_PATH) -> list[SourceConfig]:
    """Return the sources sorted by priority. Skip sources must carry a reason (17.3)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = []
    for entry in data["sources"]:
        method = entry["method"]
        if method not in METHODS:
            raise RegistryError(f"{entry['id']}: unknown method {method!r}")
        if method == "skip" and not entry.get("reason"):
            raise RegistryError(f"{entry['id']}: skip sources need a reason")
        sources.append(
            SourceConfig(
                id=entry["id"],
                priority=int(entry["priority"]),
                name=entry["name"],
                kind=entry["kind"],
                method=method,
                base_url=entry.get("base_url"),
                entry_points=list(entry.get("entry_points") or []),
                notes=" ".join(str(entry.get("notes") or "").split()),
                reason=" ".join(str(entry.get("reason") or "").split()),
                raw=entry,
            )
        )
    return sorted(sources, key=lambda s: (s.priority, s.name))


def select(sources: list[SourceConfig], wanted: list[str]) -> set[str]:
    """Map `--sources` values (ids or names, any case) to source ids.

    Raises RegistryError naming any value that matches no source.
    """
    lookup = {}
    for source in sources:
        lookup[source.id.casefold()] = source.id
        lookup[source.name.casefold()] = source.id
    unknown = [w for w in wanted if w.casefold() not in lookup]
    if unknown:
        raise RegistryError(f"unknown source(s): {', '.join(unknown)}")
    return {lookup[w.casefold()] for w in wanted}
