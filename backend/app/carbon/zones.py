"""Coordinates -> Electricity Maps zone, offline (spec §4).

Uses the Swedish bidding-zone shapes from Electricity Maps' zone-finder (MIT), pinned
in data/grid_zones_se.geojson, so no coordinates leave the server. Like zone-finder,
a point just outside the (simplified) coastline gets the nearest zone within 50 km.
Points outside Sweden's bounding box get no zone ("failed").
"""
from __future__ import annotations

import json
import math
from functools import lru_cache

from app import config
from app.power.master_sheet import in_sweden

ZONES_FILE = "grid_zones_se.geojson"
MAX_NEAREST_KM = 50


@lru_cache(maxsize=1)
def _polygons() -> list[tuple[str, list[list[list[float]]]]]:
    data = json.loads((config.DATA_DIR / ZONES_FILE).read_text(encoding="utf-8"))
    out = []
    for f in data["features"]:
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        out += [(f["properties"]["zone"], rings) for rings in polys]
    return out


def _in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _in_polygon(lon: float, lat: float, rings) -> bool:
    return _in_ring(lon, lat, rings[0]) and not any(_in_ring(lon, lat, h) for h in rings[1:])


def _km_to_segment(lon, lat, a, b) -> float:
    kx = 111.32 * math.cos(math.radians(lat))  # km per degree, locally flat
    ax, ay, bx, by = (a[0] - lon) * kx, (a[1] - lat) * 110.57, (b[0] - lon) * kx, (b[1] - lat) * 110.57
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + t * dx, ay + t * dy)


def zone_for(lat: float | None, lon: float | None) -> str | None:
    """'SE-SE3' etc., or None when there are no coordinates or they're outside Sweden."""
    if lat is None or lon is None or not in_sweden(lat, lon):
        return None
    for zone, rings in _polygons():
        if _in_polygon(lon, lat, rings):
            return zone
    best = min(
        ((_km_to_segment(lon, lat, a, b), zone) for zone, rings in _polygons()
         for ring in rings for a, b in zip(ring, ring[1:] + ring[:1])),
        default=None,
    )
    return best[1] if best and best[0] <= MAX_NEAREST_KM else None
