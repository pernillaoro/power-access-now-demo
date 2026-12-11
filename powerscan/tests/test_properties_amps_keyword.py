"""Property test: a bare-`A` ampere figure needs a nearby power keyword (design Property 3).

For any n in 16–10,000 written as "<n> A", `amps` returns n when a Power_Keyword_Pattern
term lies within the 45 chars before the figure or the 25 chars after the unit, and returns
nothing when no such term is present (or the only one sits just outside that window).

**Validates: Requirements 9.3**
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import amps
from src.rules import regex

BEFORE = 45  # Req 9.3: chars before the figure
AFTER = 25   # Req 9.3: chars after the unit

# Lowercase words that match neither the Power_Keyword_Pattern nor a street suffix, so
# neither the keyword check nor the street/capitalised-word rejection (Req 9.4) is triggered.
FILLER = [
    "lokal", "kontor", "yta", "med", "och", "bra", "ljus", "nära", "centrum",
    "parkering", "lager", "hyra", "entré", "kök", "vind", "port", "golv", "tak",
    "rum", "hiss",
]
# Lowercase terms that each match the Power_Keyword_Pattern on their own.
KEYWORDS = [
    "el", "elkapacitet", "elcentral", "elförsörjning", "elanslutning", "säkring",
    "ström", "kapacitet", "kraft", "servis", "abonnemang", "fas", "matning",
    "spänning", "ampere", "amp",
]

assert not any(regex("power_keyword").search(w) for w in FILLER)
assert not any(regex("street_suffix").search(w) for w in FILLER)
assert all(regex("power_keyword").search(k) for k in KEYWORDS)

AMPS = st.integers(min_value=16, max_value=10_000)
KEYWORD = st.sampled_from(KEYWORDS)
WORDS = st.lists(st.sampled_from(FILLER), max_size=6).map(" ".join)


@st.composite
def figures(draw):
    """(rendered "<n> A", n), with optional space thousands grouping for n >= 1000."""
    n = draw(AMPS)
    if n >= 1000 and (n >= 10_000 or draw(st.booleans())):
        digits = f"{n:,}".replace(",", " ")  # 10000 -> "10 000" (regex allows <= 4 plain digits)
    else:
        digits = str(n)
    return f"{digits} A", n


@st.composite
def gaps(draw, min_len, max_len):
    """A filler string of exactly the drawn length that starts and ends with a space."""
    length = draw(st.integers(min_value=min_len, max_value=max_len))
    words = draw(WORDS)
    middle = words if len(words) + 2 <= length else ""
    return (" " + middle).ljust(length)


def _text(lead, keyword_side, keyword, gap, figure, tail):
    if keyword_side == "before":
        return f"{lead} {keyword}{gap}{figure} {tail}"
    return f"{lead} {figure}{gap}{keyword} {tail}"


@settings(max_examples=200)
@given(
    lead=WORDS, tail=WORDS, keyword=KEYWORD, figure=figures(),
    side=st.sampled_from(["before", "after"]), data=st.data(),
)
def test_keyword_inside_window_keeps_value(lead, tail, keyword, figure, side, data):
    """Keyword wholly inside the 45 chars before the figure or 25 after the unit -> n."""
    limit = BEFORE if side == "before" else AFTER
    gap = data.draw(gaps(1, limit - len(keyword)), label="gap")
    rendered, n = figure
    text = _text(lead, side, keyword, gap, rendered, tail)
    assert amps(text)[0] == n, text


@settings(max_examples=200)
@given(lead=WORDS, tail=WORDS, figure=figures())
def test_no_keyword_yields_nothing(lead, tail, figure):
    """Only lowercase filler around the figure -> no ampere value."""
    rendered, _ = figure
    text = f"{lead} {rendered} {tail}"
    assert amps(text) == (None, None, None), text


@settings(max_examples=200)
@given(
    lead=WORDS, tail=WORDS, keyword=KEYWORD, figure=figures(),
    side=st.sampled_from(["before", "after"]), extra=st.integers(min_value=0, max_value=30),
    data=st.data(),
)
def test_keyword_just_outside_window_yields_nothing(lead, tail, keyword, figure, side, extra, data):
    """Keyword ending >= 45 chars before the figure, or starting >= 25 chars after the unit."""
    limit = BEFORE if side == "before" else AFTER
    gap = data.draw(gaps(limit + extra, limit + extra), label="gap")
    rendered, _ = figure
    text = _text(lead, side, keyword, gap, rendered, tail)
    assert amps(text) == (None, None, None), text
