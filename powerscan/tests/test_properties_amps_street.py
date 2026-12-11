"""Property test: street numbers and `A-<capital>` are never amperes (design Property 4).

For any street-word stem (gatan, vägen, …) and number n, "<street> <n> A" yields no ampere;
for any n and capital letter X, "<n> A-<X>" yields no ampere. A power keyword is always
placed next to the figure, and each example checks that the same text without the street
word / `-X` tail does yield n, so the rejection comes from Req 9.4 / 9.5 and not from the
missing-keyword rule (Req 9.3) or the value range (Req 9.2).
**Validates: Requirements 9.4, 9.5**
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import amps
from src.rules import regex

# Req 9.4 street/place word endings (config/rules.yaml `street_suffix`).
STREET_SUFFIXES = ["gatan", "vägen", "väg", "gränd", "torg", "allén", "plan", "backe", "stig", "led"]
# Lowercase power keyword placed near the figure so Req 9.3 is satisfied.
KEYWORD = "elanslutning"
# Neutral lowercase word for the control text: no keyword, no street suffix, not capitalised.
NEUTRAL = "med"
CAPITALS = "ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ"

assert all(regex("street_suffix").search(s) for s in STREET_SUFFIXES)
assert regex("power_keyword").search(KEYWORD)
assert not regex("power_keyword").search(NEUTRAL)
assert not regex("street_suffix").search(NEUTRAL)

AMPS = st.integers(min_value=16, max_value=10_000)
UNIT_SPACE = st.sampled_from(["", " "])


@st.composite
def street_words(draw: st.DrawFn) -> str:
    """Random lowercase prefix + street suffix, optionally capitalised ("Storgatan")."""
    prefix = draw(st.text(alphabet="abcdefghijklmnopqrstuvwxyzåäö", max_size=10))
    word = prefix + draw(st.sampled_from(STREET_SUFFIXES))
    return word.capitalize() if draw(st.booleans()) else word


@st.composite
def figures(draw: st.DrawFn) -> tuple[int, str]:
    """An ampere value n with a text form the ampere regex accepts (`1600` or `1 600`)."""
    n = draw(AMPS)
    if n >= 1000 and (n == 10_000 or draw(st.booleans())):
        thousands, rest = divmod(n, 1000)
        return n, f"{thousands} {rest:03d}"
    return n, str(n)


@settings(max_examples=200)
@given(
    street=street_words(),
    figure=figures(),
    space=UNIT_SPACE,
    keyword_after=st.booleans(),
)
def test_street_number_is_never_amperes(street, figure, space, keyword_after):
    n, written = figure

    def text_with(word: str) -> str:
        core = f"{word} {written}{space}A"
        return f"{core}, {KEYWORD} finns" if keyword_after else f"Bra {KEYWORD}. {core}, Stockholm"

    # Control: with a neutral word in front, the keyword makes the figure valid.
    assert amps(text_with(NEUTRAL))[0] == n
    # The street word directly before the figure makes it a house number (Req 9.4).
    assert amps(text_with(street)) == (None, None, None)


@settings(max_examples=200)
@given(
    figure=figures(),
    space=UNIT_SPACE,
    dash=st.sampled_from(["-", "–"]),
    capital=st.sampled_from(CAPITALS),
    tail=st.sampled_from(["", ",", " ", "ab", ", Bollnäs"]),
    keyword_after=st.booleans(),
)
def test_a_dash_capital_is_never_amperes(figure, space, dash, capital, tail, keyword_after):
    n, written = figure

    def text_with(suffix: str) -> str:
        core = f"{NEUTRAL} {written}{space}A{suffix}"
        return f"{core} {KEYWORD} finns" if keyword_after else f"Bra {KEYWORD} {core}"

    # Control: without the `-X` tail the same figure is a valid ampere value.
    assert amps(text_with(tail if tail.startswith((",", " ")) else ""))[0] == n
    # `<n> A-<X>` is an address or range, not amperes (Req 9.5).
    assert amps(text_with(f"{dash}{capital}{tail}")) == (None, None, None)
