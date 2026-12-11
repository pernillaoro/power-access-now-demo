"""Example and boundary tests for `extract.power` (Requirements 10.4, 10.8, 10.9, 10.10)."""
import pytest

from src.extract import power, power_figure


# --- Requirement 10.8: decimal comma MW figure -------------------------------------

def test_decimal_comma_mw_returns_2400():
    kw, context = power("2,4 MW abonnerad effekt")
    assert kw == pytest.approx(2400)
    assert "2,4 MW" in context


def test_decimal_comma_mw_stated_uses_dot():
    figure = power_figure("2,4 MW abonnerad effekt")
    assert figure is not None
    assert figure.stated == "2.4 MW"


# --- Requirement 10.9: charger figure is excluded ----------------------------------

def test_charger_figure_returns_none():
    assert power("Tre 500 kW snabbladare") == (None, None)
    assert power_figure("Tre 500 kW snabbladare") is None


# --- Requirement 10.10: gas connection excluded, grid connection kept --------------

def test_gas_connection_ignored_grid_connection_kept():
    kw, context = power("20 MW gasanslutning samt 7 MW strömanslutning")
    assert kw == pytest.approx(7000)
    assert "7 MW" in context


def test_gas_connection_stated_is_grid_figure():
    figure = power_figure("20 MW gasanslutning samt 7 MW strömanslutning")
    assert figure is not None
    assert figure.stated == "7 MW"


# --- Requirement 10.4: values below 50 kW after conversion are ignored -------------

@pytest.mark.parametrize(
    "text, expected",
    [
        ("Elanslutning 49 kW", None),
        ("Elanslutning 50 kW", 50),
        ("Elanslutning 0,049 MW", None),
        ("Elanslutning 0,05 MW", 50),
    ],
)
def test_50_kw_boundary(text, expected):
    kw, context = power(text)
    if expected is None:
        assert kw is None
        assert context is None
    else:
        assert kw == pytest.approx(expected)
        assert context is not None
