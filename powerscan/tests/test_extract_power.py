"""Unit tests for `extract.power` detection, conversion and exclusion (Requirement 10)."""
import pytest

from src.extract import kw_from, power, power_figure


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [(550, "kW", 550), (550, "kVA", 550), (2.4, "MW", 2400), (1.5, "MVA", 1500)],
)
def test_kw_from_converts_units(value, unit, expected):
    assert kw_from(value, unit) == expected


def test_kw_from_rejects_unknown_unit():
    with pytest.raises(ValueError):
        kw_from(1, "kV")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2,4 MW abonnerad effekt", 2400),                          # Req 10.8
        ("20 MW gasanslutning samt 7 MW strömanslutning", 7000),    # Req 10.10
        ("Anslutningseffekt 1 600 kW", 1600),                       # space thousands
        ("Effekt 1\u00a0600 kW", 1600),                             # non-breaking space
        ("Transformator 800 kVA", 800),                             # kVA counted as kW
        ("Lokalen har 150 kW och 300 kW", 300),                     # largest wins
        ("Yta 120, 500 kW el", 500),                                # stray leading digits
        ("Effekt 2.5MW.", 2500),                                    # no space, trailing dot
    ],
)
def test_accepted_values(text, expected):
    assert power(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "Tre 500 kW snabbladare",                     # Req 10.9: exclusion word after unit
        "Effekt 500 kW-laddare",                      # exclusion word joined by a dash
        "Solcellsanläggning på taket, 200 kW",        # exclusion in window, no grid term
        "Effekt 40 kW",                               # below 50 kW
        "Förbrukning 500 kWh per år",                 # kWh is not a power unit
        "Effekt 500 kw",                              # units are case-sensitive
        "",
        None,
    ],
)
def test_rejected_values(text):
    assert power(text) == (None, None)


def test_grid_term_keeps_figure_despite_exclusion_in_window():
    assert power("Fjärrvärme finns. Abonnerad effekt 400 kW")[0] == 400


def test_context_is_sixty_chars_around_figure():
    text = "x" * 100 + " 2,4 MW " + "y" * 100
    _, context = power(text)
    assert context == "x" * 59 + " 2,4 MW " + "y" * 59
    assert len(context) <= 6 + 2 * 60


def test_power_figure_keeps_stated_figure():
    figure = power_figure("2,4 MW abonnerad effekt")
    assert figure.kw == 2400
    assert figure.stated == "2.4 MW"
    assert power_figure("El: 550 kW").stated == "550 kW"
