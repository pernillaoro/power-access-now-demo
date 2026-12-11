"""Flag rendering, inclusion, de-duplication and ranking (tasks 9–12; Properties 8, 12–16).

**Validates: Requirements 2.1–2.5, 11.5, 13.1–13.8, 14.1–14.3**
"""
import random
from datetime import date

from hypothesis import given, settings
from hypothesis import strategies as st

from src.dedupe import address_key, dedupe, merge_group, should_merge
from src.filter import include
from src.models import MasterRow, Normalised
from src.rank import rank, sort_key
from src.write_output import render_flags

ORDER = ["transformer", "HV", "datacenter", "power mentioned (no figure)", "check figure"]
RAW_FLAGS = ["transformer", "HV", "datacenter", "power mentioned", "check figure"]


def rec(source="a", address="Kantyxegatan 3", area=None, kw=None, flags=(), url=None, first_seen=None, **kw_):
    return Normalised(
        source=source, url=url or f"https://{source}.invalid/{address}/{area}", kind="Rent",
        address=address, area_m2=area, kw_norm=kw, flags=list(flags), first_seen=first_seen, **kw_,
    )


# -- Property 8 --------------------------------------------------------------------------

@settings(max_examples=200)
@given(st.lists(st.sampled_from(RAW_FLAGS), unique=True).flatmap(st.permutations))
def test_property_8_flag_order(flags):
    rendered = render_flags(flags, has_kw=False).split(", ") if flags else []
    expected = [ORDER[RAW_FLAGS.index(f)] for f in RAW_FLAGS if f in flags]
    assert rendered == expected


# -- Property 12 -------------------------------------------------------------------------

@settings(max_examples=200)
@given(
    st.one_of(st.none(), st.floats(min_value=0, max_value=1000, allow_nan=False)),
    st.one_of(st.none(), st.integers(min_value=0, max_value=5000)),
    st.lists(st.sampled_from(RAW_FLAGS), unique=True),
    st.booleans(),
)
def test_property_12_inclusion(kw, area, flags, in_sweden):
    record = rec(kw=kw, area=area, flags=flags, in_sweden=in_sweden)
    expected = in_sweden and (
        (kw is not None and kw >= 130) or (area is not None and area >= 1000)
        or bool({"transformer", "HV", "datacenter"} & set(flags))
    )
    assert include(record) is expected


def test_inclusion_boundaries():
    assert include(rec(kw=130)) and not include(rec(kw=129.99))
    assert include(rec(area=1000)) and not include(rec(area=999))
    assert not include(rec(flags=["power mentioned"]))


# -- Property 13 -------------------------------------------------------------------------

STREETS = st.sampled_from(["Kantyxegatan", "Munksjögatan", "Västberga Allé", "Norra Bulltoftavägen", "Åsgränd"])


@settings(max_examples=200)
@given(STREETS, st.integers(min_value=1, max_value=999), st.sampled_from(["", " A", "–10", "-12 B"]))
def test_property_13_address_key(street, number, suffix):
    address = f"{street} {number}{suffix}"
    key = address_key(address)
    assert key and address_key(key) == key
    variants = [address.upper(), address.lower(), address.replace(" ", "  "),
                address.replace("ä", "a").replace("å", "a").replace("ö", "o").replace("é", "e"),
                address.replace(" ", "-", 1), address.replace(" ", ". ", 1)]
    assert {address_key(v) for v in variants} == {key}


def test_address_key_examples():
    assert address_key("Kantyxegatan 3") == "kantyxegatan3"
    assert address_key("Munksjögatan 8–10") == "munksjogatan8"
    assert address_key("Industriområdet") == ""


# -- Property 14 -------------------------------------------------------------------------

@settings(max_examples=200)
@given(
    st.sampled_from(["a", "b"]), st.sampled_from(["Exportgatan 19", "Exportgatan 21", "Exportgatan"]),
    st.one_of(st.none(), st.integers(min_value=100, max_value=20_000)),
    st.one_of(st.none(), st.integers(min_value=100, max_value=20_000)),
)
def test_property_14_merge_rule(source_b, address_b, area_a, area_b):
    a = rec(source="a", address="Exportgatan 19", area=area_a)
    b = rec(source=source_b, address=address_b, area=area_b)
    close = area_a is None or area_b is None or abs(area_a - area_b) <= 0.10 * max(area_a, area_b)
    expected = source_b != "a" and address_b == "Exportgatan 19" and close
    assert should_merge(a, b) is expected
    assert len(dedupe([a, b])) == (1 if expected else 2)


# -- Property 15 -------------------------------------------------------------------------

@settings(max_examples=200)
@given(st.lists(
    st.tuples(
        st.one_of(st.none(), st.integers(min_value=1000, max_value=1050)),
        st.one_of(st.none(), st.floats(min_value=50, max_value=5000, allow_nan=False)),
        st.lists(st.sampled_from(RAW_FLAGS[:3]), unique=True),
        st.dates(min_value=date(2026, 1, 1), max_value=date(2026, 12, 31)),
    ),
    min_size=1, max_size=4,
))
def test_property_15_merged_row(specs):
    group = [rec(source=f"s{i}", area=a, kw=k, flags=f, first_seen=d) for i, (a, k, f, d) in enumerate(specs)]
    row = merge_group(group)
    areas = [r.area_m2 for r in group if r.area_m2 is not None]
    assert row.size_m2 == (max(areas) if areas else None)
    assert row.sources == sorted({r.source for r in group})
    assert row.first_seen == min(r.first_seen for r in group)
    best_kw = max((r.kw_norm if r.kw_norm is not None else -1) for r in group)
    assert (row.kw_norm if row.kw_norm is not None else -1) == best_kw
    winner = next(r for r in group if r.url == row.link)
    assert winner.kw_norm == row.kw_norm


def test_merge_uses_display_names_and_winner_link():
    weak = rec(source="lokalguiden", area=5000, kw=None)
    strong = rec(source="objektvision", area=5200, kw=1053, flags=["HV"])
    [row] = dedupe([weak, strong], {"lokalguiden": "Lokalguiden", "objektvision": "Objektvision"})
    assert row.sources == ["Lokalguiden", "Objektvision"]
    assert row.link == strong.url and row.size_m2 == 5200 and row.kw_norm == 1053


# -- Property 16 -------------------------------------------------------------------------

ROWS = st.lists(
    st.builds(
        MasterRow,
        kw_norm=st.one_of(st.none(), st.sampled_from([100.0, 500.0, 1053.0])),
        power_flags=st.lists(st.sampled_from(RAW_FLAGS), unique=True),
        size_m2=st.one_of(st.none(), st.sampled_from([1000, 5000])),
        address=st.sampled_from(["A-gatan 1", "B-gatan 2"]),
        link=st.text(alphabet="abc", min_size=1, max_size=3),
    ),
    max_size=12,
    # Every Master_Row has its own listing URL, so (Address, Link) breaks all ties.
    unique_by=lambda r: r.link,
)


@settings(max_examples=200)
@given(ROWS, st.randoms())
def test_property_16_deterministic_dense_rank(rows, rnd):
    first = [(r.kw_norm, r.address, r.link, tuple(r.power_flags), r.size_m2) for r in rank(list(rows))]
    shuffled = list(rows)
    rnd.shuffle(shuffled)
    ranked = rank(shuffled)
    assert [(r.kw_norm, r.address, r.link, tuple(r.power_flags), r.size_m2) for r in ranked] == first
    assert [r.rank for r in ranked] == list(range(1, len(rows) + 1))
    assert all(sort_key(a) <= sort_key(b) for a, b in zip(ranked, ranked[1:]))


def test_rank_order_example():
    rows = [
        MasterRow(address="size only", size_m2=90000),
        MasterRow(address="strong flag", size_m2=1000, power_flags=["transformer"]),
        MasterRow(address="small kW", kw_norm=165),
        MasterRow(address="big kW", kw_norm=7000),
    ]
    random.Random(1).shuffle(rows)
    assert [r.address for r in rank(rows)] == ["big kW", "small kW", "strong flag", "size only"]
