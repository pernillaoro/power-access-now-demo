"""Classes and texts (spec §5.1 and §7). Texts come only from these templates."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.carbon.settings import BANDS, ZONES

STOCKHOLM = ZoneInfo("Europe/Stockholm")


@dataclass
class ZoneFigures:
    zone: str
    latest: float | None = None
    latest_time: datetime | None = None  # UTC, naive or aware
    avg_24h: float | None = None
    min_24h: float | None = None
    max_24h: float | None = None
    avg_long_term: float | None = None
    is_estimated: bool | None = None


def band(value: float):
    return next(b for b in BANDS if value >= b[0])


def classify(f: ZoneFigures) -> str | None:
    """Class A–E on the long-term average, else the 24 h average, else the latest value."""
    value = next((v for v in (f.avg_long_term, f.avg_24h, f.latest) if v is not None), None)
    return None if value is None else band(round(value))[1]


def _local(t: datetime) -> str:
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return t.astimezone(STOCKHOLM).strftime("%Y-%m-%d %H:%M")


def texts(f: ZoneFigures | None, attribution: bool = True, source: str = "electricitymaps") -> tuple[str, str, str]:
    """(template id, Swedish text, English text). Numbers are whole grams."""
    if f is None or f.zone not in ZONES or all(v is None for v in (f.avg_long_term, f.avg_24h, f.latest)):
        return ("T0", "Klimatintensitet saknas för denna plats just nu.",
                "Carbon intensity is not available for this site right now.")
    short, city = ZONES[f.zone]
    n = lambda v: f"{round(v)}"  # noqa: E731
    if f.avg_long_term is not None:
        _, _, sv, en, _ = band(round(f.avg_long_term))
        latest_sv = latest_en = ""
        if f.latest is not None and f.latest_time is not None:
            latest_sv = f" Senast uppmätt: {n(f.latest)} g CO₂e/kWh ({_local(f.latest_time)})."
            latest_en = f" Latest reading: {n(f.latest)} gCO₂e/kWh ({_local(f.latest_time)})."
        tid = "T1"
        sv_text = (f"Elen i elområde {short} ({city}) har en klimatintensitet på i snitt {n(f.avg_long_term)} "
                   f"g CO₂e/kWh under det senaste året – {sv.lower()} jämfört med europeiska nivåer.{latest_sv}")
        en_text = (f"Electricity in bidding zone {short} ({city}) has averaged {n(f.avg_long_term)} gCO₂e/kWh "
                   f"over the past year – {en.lower()} by European standards.{latest_en}")
    elif f.avg_24h is not None and f.min_24h is not None and f.max_24h is not None:
        _, _, sv, en, _ = band(round(f.avg_24h))
        tid = "T2"
        sv_text = (f"Elen i elområde {short} ({city}) har haft en klimatintensitet på i snitt {n(f.avg_24h)} "
                   f"g CO₂e/kWh det senaste dygnet (mellan {n(f.min_24h)} och {n(f.max_24h)}) – {sv.lower()}.")
        en_text = (f"Electricity in bidding zone {short} ({city}) averaged {n(f.avg_24h)} gCO₂e/kWh over the "
                   f"last 24 hours (range {n(f.min_24h)}–{n(f.max_24h)}) – {en.lower()}.")
    else:
        _, _, sv, en, _ = band(round(f.latest))
        tid = "T3"
        sv_text = f"Senast uppmätta klimatintensitet för elen i elområde {short} är {n(f.latest)} g CO₂e/kWh ({sv.lower()})."
        en_text = f"The latest carbon intensity of electricity in bidding zone {short} is {n(f.latest)} gCO₂e/kWh ({en.lower()})."
    if f.is_estimated:
        sv_text, en_text = sv_text + " (uppskattat värde)", en_text + " (estimated)"
    if attribution:
        from app.carbon.settings import ATTRIBUTION
        a_sv, a_en = ATTRIBUTION.get(source, ATTRIBUTION["electricitymaps"])
        sv_text, en_text = f"{sv_text} {a_sv}", f"{en_text} {a_en}"
    return tid, sv_text, en_text
