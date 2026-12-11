"""Property test for `extract.flags` trigger detection (design Property 7).

**Validates: Requirements 11.1, 11.2, 11.3, 11.4**
"""
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from src.extract import flags

# Case-insensitive triggers per flag, as listed in the `flags:` section of rules.yaml.
CASE_INSENSITIVE_TRIGGERS = {
    "transformer": [
        "nätstation",
        "transformatorstation",
        "egen transformator",
        "egna transformatorer",
        "trafo",
    ],
    "HV": ["högspänning", "mellanspänning"],
    "datacenter": ["serverhall", "datacenter", "datahall"],
    "power mentioned": [
        "elkapacitet",
        "strömkapacitet",
        "kraftförsörjning",
        "kraftanslutning",
        "förstärkt el",
        "uppsäkrad",
    ],
}

# `kV` spellings other than the stated case; these must not raise HV (Req 11.2).
WRONG_CASE_KV = ["KV", "kv", "Kv"]

WORDS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzåäöABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ0123456789.,:-",
    min_size=1,
    max_size=10,
)


@st.composite
def case_variant(draw, trigger: str) -> str:
    """Return `trigger` with each letter independently upper- or lower-cased."""
    uppers = draw(st.lists(st.booleans(), min_size=len(trigger), max_size=len(trigger)))
    return "".join(c.upper() if up else c for c, up in zip(trigger, uppers))


@st.composite
def keyword_triggers(draw):
    """(trigger, expected flags) for a case-varied case-insensitive trigger."""
    flag = draw(st.sampled_from(sorted(CASE_INSENSITIVE_TRIGGERS)))
    trigger = draw(st.sampled_from(CASE_INSENSITIVE_TRIGGERS[flag]))
    return draw(case_variant(trigger)), [flag]


@st.composite
def kv_triggers(draw):
    """(trigger, expected flags) for a `<n> kV` token in the stated or another case."""
    number = draw(st.integers(min_value=0, max_value=99_999))
    gap = draw(st.sampled_from(["", " "]))
    if draw(st.booleans()):
        return f"{number}{gap}kV", ["HV"]
    return f"{number}{gap}{draw(st.sampled_from(WRONG_CASE_KV))}", []


# Feature: property-power-scan, Property 7: Each flag is present exactly when its pattern matches
@settings(max_examples=200)
@given(
    words=st.lists(WORDS, max_size=20),
    case=st.one_of(keyword_triggers(), kv_triggers()),
    data=st.data(),
)
def test_inserting_one_trigger_adds_exactly_that_flag(words, case, data):
    base = " ".join(words)
    assume(flags(base) == [])

    trigger, expected = case
    position = data.draw(st.integers(min_value=0, max_value=len(words)), label="position")
    text = " ".join(words[:position] + [trigger] + words[position:])

    assert flags(text) == expected
