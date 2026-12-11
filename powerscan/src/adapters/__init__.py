"""Per-source adapters: list() -> Iterable[ListingRef], fetch(ref) -> RawListing.

`build` returns the adapter for a non-skipped source (Requirement 17.4). Sitemap and
list-page sources share one parameterised class each; Objektvision, Lokalguiden,
Newsec and Bolagsplatsen have their own modules.
"""
from __future__ import annotations

from pathlib import Path

from src.adapters.base import Adapter, SourceUnavailable
from src.adapters.bolagsplatsen import BolagsplatsenAdapter
from src.adapters.listpages import AnchorListAdapter
from src.adapters.lokalguiden import LokalguidenAdapter
from src.adapters.newsec import NewsecAdapter
from src.adapters.objektvision import ObjektvisionAdapter
from src.adapters.sitemap import SitemapAdapter
from src.fetch import PoliteFetcher
from src.registry import PACKAGE_ROOT, SourceConfig

SPECIAL = {
    "lokalguiden": LokalguidenAdapter,
    "newsec": NewsecAdapter,
    "bolagsplatsen": BolagsplatsenAdapter,
}
BY_METHOD = {
    "sitemap": SitemapAdapter,
    "list-pages": AnchorListAdapter,
}


def build(config: SourceConfig, fetcher: PoliteFetcher | None, objektvision_export: Path | None = None) -> Adapter:
    if config.skipped:
        raise ValueError(f"{config.id} is a skip source and has no adapter")
    if config.method == "browser-export":
        path = objektvision_export or PACKAGE_ROOT / config.get("export_file", "input/objektvision_export.csv")
        return ObjektvisionAdapter(config, fetcher, Path(path))
    cls = SPECIAL.get(config.id) or BY_METHOD.get(config.method)
    if cls is None:
        raise ValueError(f"no adapter for {config.id} (method {config.method})")
    return cls(config, fetcher)


__all__ = ["Adapter", "SourceUnavailable", "build"]
