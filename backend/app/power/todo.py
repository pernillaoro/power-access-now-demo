"""What data work a site still needs. Stored on the site (todo, missing, todo_note).

    verify       Someone must ask the owner or grid operator: free capacity today is unknown
                 (a connection, fuse or flag only), the figure comes only from the team's
                 sheet, the sheet and the listing text disagree, or a curator wrote "Check:".
    complete     A field the map or ranking needs is missing: coordinates, street address,
                 town or size. Fill it from the listing page.
    extrapolate  No power figure at all. A candidate for an estimate from size, property
                 type and region (a regression fitted on sites that have figures).

A site can need several. A verified figure (SitePower.verified_kw) clears "verify" and
"extrapolate". `missing` names every empty field, including the publication date, which
is informative only and doesn't make a site "complete"-worthy on its own.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from app.power.classifier import SiteResult, amps_to_kw

if TYPE_CHECKING:
    from app.models import Site

TASKS = ("verify", "complete", "extrapolate")
NEEDED_FIELDS = ("coordinates", "address", "town", "size")
AGREE_TOLERANCE = 0.02  # the sheet and our reading agree within 2 %


def our_kw(r: SiteResult) -> float | None:
    """The size we read, normalised to kW like the sheet (amps at 400 V, cos φ 0.95)."""
    if r.available_kw is not None and r.available_basis in (None, "listing"):
        return r.available_kw
    if r.connection_kw is not None:
        return r.connection_kw
    if r.fuse_amps is not None:
        return float(round(amps_to_kw(r.fuse_amps)))
    return r.available_kw


def compute_todo(site: Site, r: SiteResult, verified_kw: float | None, sheet_note: str | None):
    listings = site.listings
    missing = []
    if site.lat is None or site.lon is None:
        missing.append("coordinates")
    if not site.address or not re.search(r"\d", site.address):
        missing.append("address")
    if not site.city:
        missing.append("town")
    if site.size_min_m2 is None and site.size_max_m2 is None:
        missing.append("size")
    if not any(l.published_on for l in listings):
        missing.append("published")
    kw = our_kw(r)
    if kw is None:
        missing.append("power_figure")

    notes = []
    if sheet_note:
        notes.append(sheet_note)
    sheet = [l.sheet_kw for l in listings if l.sheet_kw]
    if sheet and kw is not None and not sheet_note:
        theirs = max(sheet)
        if abs(theirs - kw) > AGREE_TOLERANCE * max(theirs, kw) + 1:
            notes.append(f"Sheet reads {theirs:,.0f} kW; the listing text reads {kw:,.0f} kW")
    checks = [l.note[l.note.lower().index("check:"):] for l in listings if l.note and "check:" in l.note.lower()]
    notes += checks
    if r.category == "needs_verification" and not sheet_note:
        notes.append("Free capacity today is not stated")

    todo = []
    if verified_kw is None and (r.category == "needs_verification" or notes):
        todo.append("verify")
    if any(f in missing for f in NEEDED_FIELDS):
        todo.append("complete")
    if kw is None and verified_kw is None:
        todo.append("extrapolate")
    return todo, missing, " · ".join(dict.fromkeys(notes)) or None
