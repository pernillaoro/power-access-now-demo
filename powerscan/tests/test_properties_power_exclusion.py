"""Property test: exclusion context removes a power figure unless a grid term is present
(design Property 6).

For a single power figure >= 50 kW:
- an Exclusion_Terms word as the first word after the unit (leading punctuation skipped)
  removes the figure, whatever grid terms are nearby (Req 10.5);
- an Exclusion_Terms word within 60 chars on either side of the figure removes it unless a
  Grid_Terms word is also within those 60 chars, in which case it is kept (Req 10.6);
- Exclusion_Terms or Grid_Terms words placed fully outside the 60-char window have no effect.

**Validates: Requirements 10.5, 10.6**
"""
from hypothesis import given, settings
from hypothesis import strategies as st
from pytest import approx

from src.extract import power
from src.rules import regex

REACH = 60  # Req 10.6: chars on either side of the figure

# Lowercase words that match neither Exclusion_Terms, Grid_Terms nor the power regex.
FILLER = [
    "lokal", "kontor", "yta", "med", "och", "bra", "ljus", "nära", "centrum",
    "parkering", "lager", "hyra", "entré", "kök", "vind", "port", "golv", "tak",
    "rum", "hiss",
]
# Short filler words used directly after the unit so the first word there is never an
# exclusion term (keeps Req 10.5 out of the Req 10.6 cases) while leaving window room.
LEAD = ["med", "och", "bra", "yta", "tak", "rum"]
# Words that each match Exclusion_Terms (including compounds as found in listings).
EXCLUSIONS = [
    "ladd", "laddare", "ladare", "laddbox", "laddstolp", "solcell", "solkraft",
    "solpanel", "värmepump", "kylmaskin", "panna", "gasanslutning", "fjärrvärme",
    "reservkraft", "snabbladdare", "laddstolpar", "solceller", "värmepumpar", "Laddbox",
]
# Words that each match Grid_Terms.
GRIDS = [
    "abonnerad", "anslutningseffekt", "elkraft", "nätanslutning", "strömanslutning",
    "El:", "Abonnerad",
]
# Separators between the unit and a directly following exclusion word (Req 10.5).
SEPARATORS = [" ", "  ", "-", ", ", " - ", " (", ": "]

_EXCL, _GRID = regex("exclusion"), regex("grid")
assert not any(_EXCL.search(w) or _GRID.search(w) for w in FILLER)
assert all(_EXCL.search(w) and not _GRID.search(w) for w in EXCLUSIONS)
assert all(_GRID.search(w) and not _EXCL.search(w) for w in GRIDS)
assert set(LEAD) <= set(FILLER)

# Where a term is placed relative to the figure.
PLACEMENTS = ["none", "before-in", "after-in", "before-out", "after-out"]


@st.composite
def figures(draw):
    """(rendered figure with unit, expected kW), always >= 50 kW."""
    unit = draw(st.sampled_from(["kW", "kVA", "MW", "MVA"]))
    if unit in ("kW", "kVA"):
        n = draw(st.integers(min_value=50, max_value=50_000))
        digits = f"{n:,}".replace(",", " ") if n >= 1000 and draw(st.booleans()) else str(n)
        return f"{digits} {unit}", float(n)
    tenths = draw(st.integers(min_value=1, max_value=999))  # 0,1–99,9 MW
    whole, frac = divmod(tenths, 10)
    digits = f"{whole},{frac}" if frac else str(whole)
    return f"{digits} {unit}", tenths * 100.0


@st.composite
def gaps(draw):
    """Short filler: starts and ends with a space, at most one word, 1–13 chars."""
    word = draw(st.one_of(st.just(""), st.sampled_from(FILLER)))
    extra = " " * draw(st.integers(min_value=0, max_value=2))
    return f" {word} {extra}" if word else " " + extra


@st.composite
def side(draw, inside, outside, lead):
    """Text on one side of the figure, as pieces in order going away from it.

    `inside` terms end within REACH chars of the figure; `outside` terms start at least
    REACH chars away. With `lead`, the first piece is a short filler word so the first word
    after the unit is never a term. Returns (pieces, distances to the far end of each
    inside term) so the caller can check the inside terms really are in the window.
    """
    pieces = [" " + draw(st.sampled_from(LEAD))] if lead else []
    reach = []
    for term in inside:
        pieces += [draw(gaps()), term]
        reach.append(sum(map(len, pieces)))
    pieces.append(draw(gaps()))
    if outside:
        used = sum(map(len, pieces))
        pieces.append(" " * max(REACH - used, 0))
        for term in outside:
            pieces += [term, draw(gaps())]
    pieces.append(" ".join(draw(st.lists(st.sampled_from(FILLER), max_size=4))))
    return pieces, reach


def _build(draw, figure, placed):
    """Assemble text with each (term, placement) in `placed` around `figure`."""
    terms = {p: [t for t, where in placed if where == p] for p in PLACEMENTS}
    left, left_reach = draw(side(terms["before-in"], terms["before-out"], lead=False))
    right, right_reach = draw(side(terms["after-in"], terms["after-out"], lead=True))
    assert all(d <= REACH for d in left_reach + right_reach), "generator placed term outside"
    return "".join(reversed(left)) + figure + "".join(right)


@settings(max_examples=200)
@given(data=st.data(), fig=figures(),
       excl_at=st.sampled_from(PLACEMENTS), grid_at=st.sampled_from(PLACEMENTS),
       excl=st.sampled_from(EXCLUSIONS), grid=st.sampled_from(GRIDS))
def test_exclusion_in_window_drops_figure_unless_grid_term_in_window(
    data, fig, excl_at, grid_at, excl, grid
):
    figure, expected_kw = fig
    text = _build(data.draw, figure, [(excl, excl_at), (grid, grid_at)])

    kw, context = power(text)

    excluded = excl_at.endswith("-in") and not grid_at.endswith("-in")
    if excluded:
        assert (kw, context) == (None, None), text
    else:
        assert kw == approx(expected_kw), text
        assert figure in context


@settings(max_examples=200)
@given(data=st.data(), fig=figures(), excl=st.sampled_from(EXCLUSIONS),
       sep=st.sampled_from(SEPARATORS), grid=st.sampled_from(GRIDS),
       grid_at=st.sampled_from(["none", "before-in", "after-in"]))
def test_exclusion_word_directly_after_unit_drops_figure(data, fig, excl, sep, grid, grid_at):
    figure, _ = fig
    left, _ = data.draw(side([grid] if grid_at == "before-in" else [], [], lead=False))
    tail = data.draw(gaps()) + (grid + data.draw(gaps()) if grid_at == "after-in" else "")
    text = "".join(reversed(left)) + figure + sep + excl + tail

    assert power(text) == (None, None), text
