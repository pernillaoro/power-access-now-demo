"""State_Store (task 13): Properties 17–19 and the atomic write.

**Validates: Requirements 15.1–15.9**
"""
import json
from datetime import date, timedelta
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src import state as store
from src.models import Normalised

START = date(2026, 12, 1)
LISTINGS = [("a", "https://a.invalid/1"), ("a", "https://a.invalid/2"), ("b", "https://b.invalid/1")]


def record(source, url):
    return Normalised(source=source, url=url, kind="Rent", address="Exportgatan 19", area_m2=2000)


# One run = (which listings were returned, which sources were fully scanned).
RUNS = st.lists(
    st.tuples(
        st.sets(st.sampled_from(range(len(LISTINGS)))),
        st.sets(st.sampled_from(["a", "b"])),
    ),
    min_size=1, max_size=8,
)


def play(runs):
    """Yield (run date, seen indexes, scanned sources, state before, state after)."""
    state = {}
    for day, (seen_idx, scanned) in enumerate(runs):
        run_date = START + timedelta(days=day)
        seen = [record(*LISTINGS[i]) for i in sorted(seen_idx)]
        new = store.update(state, seen, scanned | {s for s, _ in (LISTINGS[i] for i in seen_idx)}, run_date)
        yield run_date, seen_idx, scanned, state, new
        state = new


@settings(max_examples=200)
@given(RUNS)
def test_property_17_first_seen_stable(runs):
    first = {}
    for run_date, seen_idx, _, _, after in play(runs):
        for i in seen_idx:
            key = "|".join(LISTINGS[i])
            first.setdefault(key, run_date.isoformat())
            assert after[key]["first_seen"] == first[key]
            assert after[key]["last_seen"] == run_date.isoformat()


@settings(max_examples=200)
@given(RUNS)
def test_property_18_missed_runs(runs):
    for run_date, seen_idx, scanned, before, after in play(runs):
        scanned_now = scanned | {LISTINGS[i][0] for i in seen_idx}
        for i, (source, url) in enumerate(LISTINGS):
            key = f"{source}|{url}"
            if key not in after:
                continue
            entry, old = after[key], before.get(key)
            if i in seen_idx:
                assert entry["missed_runs"] == 0 and entry["removed"] is None
            elif old is None:
                continue
            elif old.get("removed"):
                assert entry["removed"] == old["removed"]
            elif source in scanned_now:
                assert entry["missed_runs"] == old["missed_runs"] + 1
                assert (entry["removed"] is not None) is (entry["missed_runs"] >= 3)
            else:
                assert entry["missed_runs"] == old["missed_runs"]


@settings(max_examples=200)
@given(RUNS)
def test_property_19_active_records(runs):
    for *_, after in play(runs):
        active = {r.key for r in store.active_records(after)}
        assert active == {k for k, e in after.items() if not e.get("removed")}


def test_removed_listing_comes_back():
    a = record(*LISTINGS[0])
    state = store.update({}, [a], {"a"}, START)
    for day in range(1, 4):
        state = store.update(state, [], {"a"}, START + timedelta(days=day))
    assert state[a.key]["removed"] == (START + timedelta(days=3)).isoformat()
    state = store.update(state, [record(*LISTINGS[0])], {"a"}, START + timedelta(days=9))
    entry = state[a.key]
    assert entry["removed"] is None and entry["missed_runs"] == 0 and entry["first_seen"] == START.isoformat()


def test_atomic_write_survives_interruption(tmp_path):
    path = tmp_path / "seen.json"
    good = store.update({}, [record(*LISTINGS[0])], {"a"}, START)
    store.save(good, path)
    broken = store.update(good, [record(*LISTINGS[1])], {"a"}, START + timedelta(days=1))
    with mock.patch("src.state.json.dump", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        store.save(broken, path)
    assert json.loads(path.read_text(encoding="utf-8")) == good
    assert [p.name for p in tmp_path.iterdir()] == ["seen.json"]
