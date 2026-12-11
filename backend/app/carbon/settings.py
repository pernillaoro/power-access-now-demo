"""Settings for grid carbon intensity (docs/site-carbon-intensity-spec.md).

The spec suggests config/carbon.yaml; this repo configures through environment
variables (app/config.py), so the tunables live here and the secrets in the env:

    ELECTRICITYMAPS_API_KEYS       one key per zone: "SE-SE3:key1,SE-SE4:key2" (free accounts
                                   cover one zone each); never commit them
    ELECTRICITYMAPS_API_KEY        one key for every zone without its own key
    ELECTRICITYMAPS_PLAN           free | trial | commercial (default free). Not commercial:
                                   carbon numbers and texts are internal only (spec §9)
    ELECTRICITYMAPS_EMISSION_FACTOR lifecycle (default) | direct
    ELECTRICITYMAPS_API_URL        default https://api.electricitymaps.com/v3
    ENTSOE_TOKEN                   ENTSO-E Transparency Platform token (app/carbon/entsoe.py)
    CARBON_SOURCE                  entsoe | electricitymaps. Default: entsoe when ENTSOE_TOKEN is
                                   set, else electricitymaps
"""
import os

API_KEY = os.getenv("ELECTRICITYMAPS_API_KEY", "")


def _zone_keys(raw: str) -> dict[str, str]:
    pairs = (item.split(":", 1) for item in raw.split(",") if ":" in item)
    return {zone.strip(): key.strip() for zone, key in pairs if zone.strip() and key.strip()}


API_KEYS = _zone_keys(os.getenv("ELECTRICITYMAPS_API_KEYS", ""))


def key_for(zone: str) -> str:
    return API_KEYS.get(zone) or API_KEY


def any_key() -> bool:
    return bool(API_KEY or API_KEYS)


PLAN = os.getenv("ELECTRICITYMAPS_PLAN", "free").strip().lower()
EMISSION_FACTOR = os.getenv("ELECTRICITYMAPS_EMISSION_FACTOR", "lifecycle").strip().lower()
API_URL = os.getenv("ELECTRICITYMAPS_API_URL", "https://api.electricitymaps.com/v3").rstrip("/")


ENTSOE_TOKEN = os.getenv("ENTSOE_TOKEN", "")
SOURCE = os.getenv("CARBON_SOURCE", "").strip().lower() or ("entsoe" if ENTSOE_TOKEN else "electricitymaps")

ATTRIBUTION = {  # (Swedish, English)
    "electricitymaps": ("Källa: Electricity Maps.", "Source: Electricity Maps."),
    "entsoe": ("Källa: ENTSO-E (egen beräkning).", "Source: ENTSO-E, own calculation."),
}


def public(source: str | None = None) -> bool:
    """May carbon figures be shown to the public? Electricity Maps: only on a commercial plan
    (spec §9). ENTSO-E: its transparency data may be reused with the source named."""
    return (source or SOURCE) == "entsoe" or PLAN == "commercial"


def basis(source: str) -> str:
    """What history values are comparable on: never mix sources or factor types."""
    return EMISSION_FACTOR if source == "electricitymaps" else f"{source}-lifecycle"


ZONES = {  # key: (short, city)
    "SE-SE1": ("SE1", "Luleå"),
    "SE-SE2": ("SE2", "Sundsvall"),
    "SE-SE3": ("SE3", "Stockholm"),
    "SE-SE4": ("SE4", "Malmö"),
}


def zone_name(key: str) -> str:
    short, city = ZONES[key]
    return f"Sweden – {short} ({city})"


# Classes on gCO2eq/kWh (spec §5.1): lower bound, class, SV label, EN label, colour.
BANDS = [
    (500, "E", "Mycket hög", "Very high", "#d73027"),
    (300, "D", "Hög", "High", "#fc8d59"),
    (150, "C", "Måttlig", "Moderate", "#fee08b"),
    (50, "B", "Låg", "Low", "#91cf60"),
    (0, "A", "Mycket låg", "Very low", "#1a9850"),
]

LONG_TERM_DAYS = 365
LONG_TERM_MIN_DAYS = 30  # fewer days stored: no long-term average yet (spec §6)
MAX_RETRIES = 3
