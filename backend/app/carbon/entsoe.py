"""Grid carbon intensity computed from ENTSO-E generation data (an alternative to Electricity Maps).

ENTSO-E's Transparency Platform publishes "Actual Generation per Production Type"
(documentType A75, processType A16) per bidding zone. For each hour:

    carbon intensity = Σ (MW of type × lifecycle gCO₂e/kWh of type) / Σ MW

This is the intensity of what the zone *produces*: unlike Electricity Maps it ignores
electricity flowing in from other zones. One call per zone per run (all types at once).

Token: ENTSOE_TOKEN (register on transparency.entsoe.eu, ask for RESTful API access,
then generate a token under My Account Settings).
"""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Callable

API_URL = "https://web-api.tp.entsoe.eu/api"
SOURCE = "entsoe"

# EIC codes of the Swedish bidding zones.
EIC = {
    "SE-SE1": "10Y1001A1001A44P",
    "SE-SE2": "10Y1001A1001A45N",
    "SE-SE3": "10Y1001A1001A46L",
    "SE-SE4": "10Y1001A1001A47J",
}

# Lifecycle emission factors, gCO₂e/kWh, per ENTSO-E production type (psrType).
# IPCC AR5 WG3 Annex III (2014) medians where it gives one; oil from Electricity Maps'
# defaults (IPCC has no median). "Other" (B20) and waste (B17) are, in Sweden, mostly
# biomass and waste CHP: counted as biomass. Storage is left out (it moves, not makes, power).
FACTORS = {
    "B01": ("Biomass", 230),
    "B02": ("Lignite", 820),
    "B03": ("Coal-derived gas", 820),
    "B04": ("Gas", 490),
    "B05": ("Hard coal", 820),
    "B06": ("Oil", 650),
    "B07": ("Oil shale", 650),
    "B08": ("Peat", 820),
    "B09": ("Geothermal", 38),
    "B10": ("Hydro pumped storage", 24),
    "B11": ("Hydro run-of-river", 24),
    "B12": ("Hydro reservoir", 24),
    "B13": ("Marine", 17),
    "B14": ("Nuclear", 12),
    "B15": ("Other renewable", 230),
    "B16": ("Solar", 48),
    "B17": ("Waste", 230),
    "B18": ("Wind offshore", 12),
    "B19": ("Wind onshore", 11),
    "B20": ("Other", 230),
}

# Returns (HTTP status, response text). Injected in tests.
TextGetter = Callable[[dict], tuple[int, str]]


def http_get_text(params: dict) -> tuple[int, str]:
    req = urllib.request.Request(f"{API_URL}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "EnergyAds/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def window(now: datetime, hours: int = 26) -> tuple[str, str]:
    """periodStart/periodEnd (UTC, yyyyMMddHHmm) covering the last `hours`, whole hours."""
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    return start.strftime("%Y%m%d%H%M"), end.strftime("%Y%m%d%H%M")


def params_for(zone: str, token: str, now: datetime) -> dict:
    start, end = window(now)
    return {"securityToken": token, "documentType": "A75", "processType": "A16",
            "in_Domain": EIC[zone], "periodStart": start, "periodEnd": end}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    return next((c for c in el if _local(c.tag) == name), None)


def _text(el, *path) -> str | None:
    for name in path:
        el = _child(el, name) if el is not None else None
    return el.text.strip() if el is not None and el.text else None


def _step(resolution: str) -> timedelta:
    m = re.fullmatch(r"PT(\d+)M", resolution or "")
    if m:
        return timedelta(minutes=int(m.group(1)))
    m = re.fullmatch(r"PT(\d+)H", resolution or "")
    return timedelta(hours=int(m.group(1))) if m else timedelta(hours=1)


def _time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def error_reason(xml: str) -> str | None:
    """ENTSO-E answers 'no data' or a bad request with an Acknowledgement document."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return "response is not XML"
    if _local(root.tag).startswith("Acknowledgement"):
        reason = _child(root, "Reason")
        return (_text(reason, "text") if reason is not None else None) or "acknowledgement without data"
    return None


def generation(xml: str) -> dict[datetime, dict[str, float]]:
    """Hourly mean MW per production type, from an A75 document. Consumption series
    (pumped storage pumping: outBiddingZone) are left out. Curve type A03 omits
    repeated points: a missing position keeps the previous value."""
    root = ET.fromstring(xml)
    sums: dict[datetime, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for ts in (e for e in root if _local(e.tag) == "TimeSeries"):
        if _child(ts, "inBiddingZone_Domain.mRID") is None:
            continue
        psr = _text(ts, "MktPSRType", "psrType")
        if psr not in FACTORS:
            continue
        a03 = (_text(ts, "curveType") or "A01") == "A03"
        for period in (e for e in ts if _local(e.tag) == "Period"):
            start = _time(_text(period, "timeInterval", "start"))
            end = _time(_text(period, "timeInterval", "end"))
            step = _step(_text(period, "resolution"))
            points = {int(_text(p, "position")): float(_text(p, "quantity"))
                      for p in period if _local(p.tag) == "Point"}
            n = int((end - start) / step)
            value = None
            for pos in range(1, n + 1):
                if pos in points:
                    value = points[pos]
                elif not a03:
                    continue
                if value is None:
                    continue
                t = start + (pos - 1) * step
                sums[t.replace(minute=0)][psr].append(value)
    return {h: {psr: sum(v) / len(v) for psr, v in types.items()} for h, types in sorted(sums.items())}


def intensity(mix: dict[str, float]) -> float | None:
    total = sum(mw for mw in mix.values() if mw > 0)
    if total <= 0:
        return None
    return sum(mw * FACTORS[psr][1] for psr, mw in mix.items() if mw > 0) / total


def hourly(xml: str) -> list[dict]:
    """Points in Electricity Maps' shape ({datetime, carbonIntensity, isEstimated}) for hours
    where every production type the zone reports has a value (the newest hour is often
    still incomplete)."""
    gen = generation(xml)
    if not gen:
        return []
    types = max(len(mix) for mix in gen.values())
    out = []
    for hour, mix in gen.items():
        ci = intensity(mix)
        if ci is not None and len(mix) == types:
            out.append({"datetime": hour.isoformat() + "Z", "carbonIntensity": round(ci, 1), "isEstimated": False})
    return out
