"""Property test: `extract.amps` returns the largest valid ampere value (design Property 2).

**Validates: Requirements 9.1, 9.6**
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from src.extract import amps

# Lowercase power keywords (each matches Power_Keyword_Pattern, none is a street suffix).
KEYWORDS = st.sampled_from(
    ["säkring", "huvudsäkring", "ström", "elanslutning", "servis", "matning", "kapacitet"]
)
# Noise vocabulary: lowercase, no digits, no capital "A", and no word that matches the
# Power_Keyword_Pattern (e.g. avoids "fastighet" via `\bfas`) or a street suffix.
NOISE_WORDS = st.sampled_from(
    ["lokal", "lager", "kontor", "med", "och", "bra", "läge", "nära", "stor", "yta",
     "hyra", "industri", "byggnad", "port", "gård", "parkering", "ventilation", "uthyres"]
)
NOISE = st.lists(NOISE_WORDS, max_size=12).map(" ".join)
SEPARATORS = st.sampled_from([" ", ", ", ". ", "; "])
VALUES = st.integers(min_value=16, max_value=10_000)


def _grouped(n: int) -> str:
    """`1600` -> `1 600`."""
    return f"{n // 1000} {n % 1000:03d}"


@st.composite
def figures(draw, value: int) -> str:
    """Render `value` plain or space-grouped; 10,000 has five digits so is always grouped."""
    if value == 10_000 or (value >= 1000 and draw(st.booleans())):
        return _grouped(value)
    return str(value)


@st.composite
def statements(draw) -> tuple[str, int]:
    """One valid ampere statement; a bare `A` is always directly preceded by a keyword."""
    value = draw(VALUES)
    unit = draw(st.sampled_from(["A", "amp", "ampere"]))
    gap = draw(st.sampled_from(["", " "]))
    body = f"{draw(figures(value))}{gap}{unit}"
    if unit == "A" or draw(st.booleans()):
        body = f"{draw(KEYWORDS)} {body}"
    return body, value


@st.composite
def ampere_texts(draw) -> tuple[str, list[int]]:
    """Valid statements interleaved with noise, joined by separators."""
    stmts = draw(st.lists(statements(), min_size=1, max_size=5))
    parts = [draw(NOISE)]
    for body, _ in stmts:
        parts += [draw(SEPARATORS), body, draw(SEPARATORS), draw(NOISE)]
    return "".join(parts), [value for _, value in stmts]


@settings(max_examples=200)
@given(ampere_texts())
def test_amps_returns_largest_value_with_digits_in_context(case):
    text, values = case
    value, context, _ = amps(text)
    expected = max(values)
    assert value == expected
    assert context is not None
    assert str(expected) in context or _grouped(expected) in context
