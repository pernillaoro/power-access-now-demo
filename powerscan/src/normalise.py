"""Normaliser: converts extracted figures to kW_norm, Basis, Stated connection and Priority.

Implements Requirement 12. Thresholds, constants and labels come from config/rules.yaml
via `src.rules`, so code and tests share one source of truth.
"""
from __future__ import annotations

import math
from dataclasses import fields

from src.models import Extracted, Normalised
from src.rules import rules, threshold

CHECK_FIGURE = "check figure"


def _normalise_rules() -> dict:
    return rules()["normalise"]


def _priority_labels() -> dict:
    return rules()["priority_labels"]


def _basis_labels() -> dict:
    return rules()["basis_labels"]


def default_voltage_v() -> float:
    """The default line voltage U in volts (Requirement 12.1)."""
    return _normalise_rules()["default_voltage_v"]


def kw_from_amps(amps: int | None, voltage_v: float | None = None) -> int | None:
    """Return √3 × U × I × cos φ / 1000 rounded to whole kW, or None below 63 A (Req 12.1).

    `voltage_v` defaults to 400 V; pass the stated voltage in volts (kV × 1000) when one
    appears in the ampere context (Req 12.2).
    """
    if amps is None or amps < threshold("amps_fuse_min"):
        return None
    voltage = default_voltage_v() if voltage_v is None else voltage_v
    cos_phi = _normalise_rules()["cos_phi"]
    return round(math.sqrt(3) * voltage * amps * cos_phi / 1000)


def priority_label(kw_norm: float | None) -> str:
    """Return the Priority label for `kw_norm` (Requirements 12.6–12.9).

    Boundaries 50 and 500 fall in the higher band. A blank (None) or non-positive value
    gives `Unknown – ranked by size`.
    """
    labels = _priority_labels()
    if kw_norm is None or kw_norm <= 0:
        return labels["unknown"]
    if kw_norm >= threshold("p1_kw"):
        return labels["p1"]
    if kw_norm >= threshold("p2_kw"):
        return labels["p2"]
    return labels["p3"]


def _format_number(value: float) -> str:
    """Render a number with `.` decimals and no trailing `.0` (10.0 -> `10`, 0.4 -> `0.4`)."""
    return f"{value:g}" if not float(value).is_integer() else str(int(value))


def _amps_basis(voltage_kv: float | None) -> str:
    labels = _basis_labels()
    if voltage_kv is None:
        return labels["amps_default"]
    return labels["amps_stated_kv"].format(kv=_format_number(voltage_kv))


def needs_check(max_amps: int | None, kw_norm: float | None) -> bool:
    """True when amps exceed 4,000 or kW_norm exceeds 50,000 (Requirement 12.10)."""
    return (max_amps is not None and max_amps > threshold("check_amps")) or (
        kw_norm is not None and kw_norm > threshold("check_kw")
    )


def normalise(extracted: Extracted) -> Normalised:
    """Return `extracted` plus kW_from_amps, kW_norm, Basis, Stated connection and Priority.

    - kW_from_amps uses the stated kV voltage from the ampere context, else 400 V (12.1, 12.2).
    - kW_norm is the larger of kW_from_amps and the stated kW; None when neither exists (12.3).
    - When kW_from_amps is strictly larger, Basis is the ampere basis (with the stated kV if
      any) and Stated connection is `<I> A` (12.2, 12.4); otherwise the stated figure wins with
      Basis `kW/MW as stated` and Stated connection as written, e.g. `2.4 MW` (12.5).
    - Priority follows kW_norm; with no kW_norm, kW_norm, Basis and Stated connection stay
      blank (12.6–12.9).
    - `check figure` is added to the flags when amps > 4,000 or kW_norm > 50,000; the row is
      kept (12.10).
    """
    voltage_kv = extracted.amps_voltage_kv
    voltage_v = voltage_kv * 1000 if voltage_kv is not None else None
    from_amps = kw_from_amps(extracted.max_amps, voltage_v)
    stated = extracted.kw_stated

    kw_norm: float | None = None
    basis: str | None = None
    stated_connection: str | None = None
    power_text: str | None = None
    if from_amps is not None and (stated is None or from_amps > stated):
        kw_norm = from_amps
        basis = _amps_basis(voltage_kv)
        stated_connection = f"{extracted.max_amps} A"
        power_text = extracted.amps_text
    elif stated is not None:
        kw_norm = stated
        basis = _basis_labels()["stated"]
        stated_connection = extracted.kw_stated_text or f"{_format_number(stated)} kW"
        power_text = extracted.kw_text

    flags = list(extracted.flags)
    if needs_check(extracted.max_amps, kw_norm) and CHECK_FIGURE not in flags:
        flags.append(CHECK_FIGURE)

    values = {f.name: getattr(extracted, f.name) for f in fields(Extracted)}
    values["flags"] = flags
    return Normalised(
        **values,
        kw_from_amps=from_amps,
        kw_norm=kw_norm,
        basis=basis,
        stated_connection=stated_connection,
        priority=priority_label(kw_norm),
        power_text=power_text,
        # Re-normalising a stored record keeps its State_Store date.
        first_seen=getattr(extracted, "first_seen", None),
    )
