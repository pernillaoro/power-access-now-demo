"""Property test for the Text_Cleaner (design Property 25, Requirement 7).

Feature: property-power-scan, Property 25: Cleaning does not change extracted figures.
"""
from __future__ import annotations

from html import escape

from hypothesis import given, settings
from hypothesis import strategies as st

from src.clean import DROP_TAGS, clean_html, strip_filenames
from src.extract import amps, area, flags, power

# Adapter-marked "similar/other listings" blocks (Req 7.2) and the HTML that matches them.
DROP_BLOCKS = [".similar-listings", "#other-objects", "section.related"]
ADAPTER_BLOCK_OPENERS = [
    ('<div class="similar-listings card">', "</div>"),
    ('<div id="other-objects">', "</div>"),
    ('<section class="related grid">', "</section>"),
]
TAG_BLOCK_OPENERS = [(f"<{tag}>", f"</{tag}>") for tag in sorted(DROP_TAGS)]

FILLER = [
    "Lagerlokal", "med", "hög", "takhöjd", "och", "goda", "kommunikationer", "nära",
    "E4", "lastkajer", "kontor", "i", "två", "plan", "Ledig", "för", "tillträde",
    "omgående", "Fastigheten", "har", "portar", "parkering", "industri", "verkstad",
]

EXTS = ["jpg", "png", "pdf", "webp", "JPG", "PNG"]


def _grouped(n: int) -> str:
    """Format an integer with a space thousands separator: 1600 -> '1 600'."""
    return f"{n:,}".replace(",", " ")


amps_value = st.integers(16, 6000).flatmap(
    lambda n: st.sampled_from([str(n), _grouped(n)])
)
kw_value = st.integers(10, 9000).flatmap(lambda n: st.sampled_from([str(n), _grouped(n)]))
mw_value = st.builds(lambda a, b: f"{a},{b}", st.integers(0, 20), st.integers(1, 9))
kv_value = st.sampled_from(["10", "11", "20", "0,4", "6"])
area_value = st.integers(50, 50000).flatmap(
    lambda n: st.sampled_from([str(n), _grouped(n)])
)

# Realistic Swedish listing phrases carrying figures or flag terms.
figure_phrase = st.one_of(
    st.builds("Elkapacitet {} A".format, amps_value),
    st.builds("säkrad för {} ampere".format, amps_value),
    st.builds("El: {} A".format, amps_value),
    st.builds("huvudsäkring {} A".format, amps_value),
    st.builds("anslutningseffekt {} kW".format, kw_value),
    st.builds("abonnerad effekt {} MW".format, mw_value),
    st.builds("{} kVA nätanslutning".format, kw_value),
    st.builds("laddare {} kW".format, kw_value),
    st.builds("mellanspänning {} kV".format, kv_value),
    st.builds("lokal om {} kvm".format, area_value),
    st.builds("yta {} m²".format, area_value),
    st.sampled_from(["egen nätstation", "serverhall", "förstärkt el", "egen transformator"]),
)
filler_phrase = st.lists(st.sampled_from(FILLER), min_size=1, max_size=6).map(" ".join)

description_text = st.lists(
    st.one_of(figure_phrase, filler_phrase), min_size=1, max_size=8
).map(". ".join)

# Figure-bearing file names; the cleaner must remove them whole (Req 7.3).
filename_core = st.one_of(
    st.builds("{}A".format, st.integers(16, 6000)),
    st.builds("{}kW".format, st.integers(50, 9000)),
    st.builds("{}kV".format, st.integers(1, 130)),
    st.builds("{}kvm".format, st.integers(50, 50000)),
    st.sampled_from(["nätstation", "serverhall", "datacenter", "trafo"]),
)
filename = st.builds(
    lambda pre, core, ext: f"{pre}{core}.{ext}",
    st.sampled_from(["", "bild-", "elcentral-", "planritning_", "IMG-2024-"]),
    filename_core,
    st.sampled_from(EXTS),
)


@st.composite
def removed_block(draw) -> str:
    """A dropped element (Req 7.1/7.2) whose content holds figures and file names."""
    opener, closer = draw(st.sampled_from(TAG_BLOCK_OPENERS + ADAPTER_BLOCK_OPENERS))
    items = draw(st.lists(st.one_of(figure_phrase, filename), min_size=1, max_size=4))
    if draw(st.booleans()):
        inner = "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>"
    else:
        inner = escape(" ".join(items))
    return f"{opener}{inner}{closer}"


noise_item = st.one_of(removed_block(), filename.map(escape))


@st.composite
def noisy_page(draw) -> tuple[str, str]:
    """Return (description, HTML page = description with noise injected)."""
    description = draw(description_text)
    words = description.split(" ")
    # Noise goes between words with a space on each side, so removing it cannot merge
    # neighbouring tokens or split one.
    inserts = draw(
        st.lists(
            st.tuples(st.integers(0, len(words)), noise_item), min_size=0, max_size=4
        )
    )
    pieces: list[str] = []
    for i, word in enumerate(words + [None]):
        pieces.extend(n for pos, n in inserts if pos == i)
        if word is not None:
            pieces.append(escape(word))
    body = " ".join(pieces)
    before = draw(st.lists(noise_item, max_size=2))
    after = draw(st.lists(noise_item, min_size=1, max_size=3))
    page = (
        "<html><body>"
        + "".join(before)
        + f'<div id="description"><p> {body} </p></div>'
        + "".join(after)
        + "</body></html>"
    )
    return description, page


def clean(html: str) -> str:
    return strip_filenames(clean_html(html, DROP_BLOCKS))


def figures(text: str) -> tuple:
    amps_value, _, kv = amps(text)
    kw, _ = power(text)
    return amps_value, kv, kw, flags(text), area(None, {"text": text})


@settings(max_examples=200)
@given(noisy_page())
def test_cleaning_does_not_change_extracted_figures(case):
    """**Validates: Requirements 7.1, 7.2, 7.3**"""
    description, page = case
    assert figures(clean(page)) == figures(description)
