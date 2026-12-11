"""Polite_Fetcher and compliance (tasks 15, 16; Property 22).

**Validates: Requirements 18.1–18.7, 19.1–19.6, 20.4**
"""
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.compliance import evidence, forbidden_reason, scrub
from src.fetch import PoliteFetcher, SourceBlocked
from src.registry import load
from tests.fakes import FakeClock, FakeSession

UA = "property-power-scan/1.0 (+contact: test@example.invalid)"
ROBOTS = "https://site.invalid/robots.txt"


def fetcher(routes, **kw):
    clock = FakeClock()
    session = FakeSession(routes)
    f = PoliteFetcher(UA, session=session, clock=clock, sleep=clock.sleep, **kw)
    return f, session, clock


def test_robots_disallow_blocks_url():
    f, session, _ = fetcher({ROBOTS: (200, "User-agent: *\nDisallow: /private/")})
    assert f.get("https://site.invalid/private/x") is None
    assert "https://site.invalid/private/x" not in session.calls
    assert f.robots_note("https://site.invalid/") == "robots.txt read; pipeline paths allowed"


def test_robots_server_error_means_disallow_all():
    f, session, _ = fetcher({ROBOTS: (503, "")})
    assert f.get("https://site.invalid/page") is None
    assert session.calls == [ROBOTS]
    assert "disallow all" in f.robots_note("https://site.invalid/")


def test_user_agent_names_project_and_contact():
    f, session, _ = fetcher({})
    assert session.headers["User-Agent"] == UA


def test_spacing_between_requests():
    f, _, clock = fetcher({ROBOTS: (404, ""), "https://site.invalid/a": (200, "ok"),
                           "https://site.invalid/b": (200, "ok")}, min_interval_s=0.08)
    f.get("https://site.invalid/a")
    f.get("https://site.invalid/b")
    assert clock.sleeps and all(s >= 0.08 - 1e-9 for s in clock.sleeps)


def test_minimum_spacing_and_concurrency_enforced():
    with pytest.raises(ValueError):
        PoliteFetcher(UA, min_interval_s=0.05)
    with pytest.raises(ValueError):
        PoliteFetcher(UA, max_concurrent_per_host=6)


def test_backoff_then_cutoff_on_429():
    f, _, clock = fetcher({ROBOTS: (404, ""), "https://site.invalid/x": (429, "")}, backoff_base_s=2.0)
    assert f.get("https://site.invalid/x") is None
    assert f.get("https://site.invalid/x") is None
    with pytest.raises(SourceBlocked):
        f.get("https://site.invalid/x")
    assert any(s >= 2.0 for s in clock.sleeps)  # exponential wait before the 2nd/3rd try
    with pytest.raises(SourceBlocked):  # host stays stopped
        f.get("https://site.invalid/other")


def test_captcha_page_stops_host():
    page = "<html><title>Just a moment...</title><div id='cf-chl-widget'></div></html>"
    f, _, _ = fetcher({ROBOTS: (404, ""), "https://site.invalid/x": (403, page)})
    with pytest.raises(SourceBlocked, match="bot check"):
        f.get("https://site.invalid/x")


# -- compliance ---------------------------------------------------------------------------

def test_fastighetsbyran_forbidden_without_permission(tmp_path):
    source = next(s for s in load() if s.id == "fastighetsbyran")
    assert forbidden_reason(source.raw, tmp_path)
    permission = tmp_path / "docs" / "permissions" / "fastighetsbyran.md"
    permission.parent.mkdir(parents=True)
    permission.write_text("Written permission received.", encoding="utf-8")
    assert forbidden_reason(source.raw, tmp_path) is None


WORDS = st.sampled_from(["Lager", "med", "800 A", "elkapacitet", "2,4 MW", "Kontakta", "oss", "på", "m²"])
CONTACTS = st.sampled_from([
    "anna.svensson@firma.se", "info@lokal-ab.com", "070-123 45 67", "+46701234567", "08-555 123 45",
])


@settings(max_examples=200)
@given(st.lists(st.one_of(WORDS, CONTACTS), max_size=80))
def test_property_22_scrubbed_and_bounded(parts):
    text = " ".join(parts)
    out = evidence(text)
    assert len(out) <= 250
    assert "@" not in out
    for phone in ("070-123 45 67", "+46701234567", "08-555 123 45", "0701234567"):
        assert phone not in out
    assert "800 A" in scrub("Kontakta anna@firma.se, 070-123 45 67. Elkapacitet 800 A")
