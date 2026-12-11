"""Bolagsplatsen adapter: sitemap of business-for-sale ads with a keep rule (Req 17.10).

Sidebar areas are unreliable, so a listing is kept only with a power figure, a power
flag, or an area stated in the main description.
"""
from __future__ import annotations

from src.adapters.sitemap import SitemapAdapter
from src.extract import _area_from_text
from src.models import Extracted


def keep_listing(extracted: Extracted) -> bool:
    has_power = extracted.max_amps is not None or extracted.kw_stated is not None
    has_flag = bool(extracted.flags)
    has_description_area = _area_from_text(extracted.text) is not None
    return has_power or has_flag or has_description_area


class BolagsplatsenAdapter(SitemapAdapter):
    def keep(self, extracted: Extracted) -> bool:
        if not keep_listing(extracted):
            return False
        # Only the description area counts; drop areas from the slug/title/sidebar.
        extracted.area_m2 = _area_from_text(extracted.text)
        return True
