"""Offline tests for the news agent (app/news): no network, a fake feed, site and model."""
import json
from pathlib import Path
from datetime import datetime

import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, make_engine
from app.models import Listing, NewsArticle, NewsSignal, Site
from app.news import run as news_run
from app.news import signals as ns

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>t</title>
<item><title>Valmet stänger fabriken i Sundsvall - Sundsvalls Tidning</title>
 <link>https://news.google.com/rss/articles/AAA</link>
 <pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate>
 <source url="https://www.st.nu">Sundsvalls Tidning</source>
 <description>&lt;a href="x"&gt;Valmet stänger fabriken&lt;/a&gt;</description></item>
<item><title>Valmet stänger fabriken i Sundsvall – 150 jobb försvinner - SVT Nyheter</title>
 <link>https://news.google.com/rss/articles/BBB</link>
 <pubDate>Tue, 01 Dec 2026 08:00:00 GMT</pubDate>
 <source url="https://www.svt.se">SVT Nyheter</source></item>
<item><title>Nytt datacenter byggs i Sundsvall - DN</title>
 <link>https://news.google.com/rss/articles/CCC</link>
 <pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate>
 <source url="https://www.dn.se">DN</source></item>
</channel></rss>"""


def test_parse_rss_strips_outlet_from_title():
    items = ns.parse_rss(RSS)
    assert items[0]["title"] == "Valmet stänger fabriken i Sundsvall"
    assert items[0]["source"] == "Sundsvalls Tidning"
    assert items[0]["date"] == datetime(2026, 11, 30, 8, 0)


def test_dedupe_groups_same_story_and_keeps_all_links():
    stories = ns.dedupe_articles(ns.parse_rss(RSS))
    valmet = [s for s in stories if "Valmet" in s["title"]]
    assert len(valmet) == 1
    assert valmet[0]["sources"] == ["https://news.google.com/rss/articles/AAA", "https://news.google.com/rss/articles/BBB"]


def test_filter_keeps_closures_and_drops_data_centres_and_expansion():
    assert ns.passes_filter("Valmet stänger fabriken i Sundsvall")
    assert ns.passes_filter("Cinis Fertilizer i konkurs")
    assert ns.passes_filter("Företaget varslar 200 i produktionen")
    assert not ns.passes_filter("Nytt datacenter byggs i Sundsvall")
    assert not ns.passes_filter("Konkursboet köps av datacenterbolag")
    assert not ns.passes_filter("Företaget expanderar och nyanställer")
    assert not ns.passes_filter("Fint väder i Sundsvall")


def test_parse_llm_json():
    assert ns.parse_llm_json("null") is None
    assert ns.parse_llm_json('```json\n{"name": "x"}\n```') == {"name": "x"}
    assert ns.parse_llm_json("not json") is None


def _item():
    return {"title": "t", "url": "https://news.google.com/rss/articles/AAA", "date": datetime(2026, 11, 30),
            "source": "ST", "summary": "", "sources": ["https://news.google.com/rss/articles/AAA"]}


def test_clean_signal_drops_figures_not_in_the_article():
    raw = {"name": "Valmets tillverkning", "place": "Sundsvall", "kind": "Nedläggning",
           "availability": "nedlaggning", "amps": 1500, "mw": 2, "area_m2": "12 000",
           "heavy": True, "power_words": False, "date": "2026-11-30"}
    text = "Fabriken på 12 000 kvadratmeter stänger. Den har en egen transformator."
    s = ns.clean_signal(raw, _item(), "https://www.st.nu/a", text)
    assert s["amps"] is None and s["mw"] is None  # not stated: removed
    assert s["area_m2"] == 12000
    assert s["power_text"] == "Ingen eluppgift i källan"
    assert s["source_url"] == "https://www.st.nu/a"


def test_clean_signal_rejects_bad_availability():
    raw = {"name": "x", "place": "y", "availability": "maybe"}
    assert ns.clean_signal(raw, _item(), "https://a", "") is None


def test_score_matches_brief():
    # Heavy industry, no figures, nedläggning: 20 + 15 + 25 = 60 -> High
    s = {"heavy": True, "availability": "nedlaggning"}
    assert ns.score(s) == 60 and ns.level(60) == "High"
    # 1 MW + power words, 4,500 m2, konkurs: 50 + 18 + 25
    assert ns.score({"mw": 1, "power_words": True, "area_m2": 4500, "availability": "konkurs"}) == 93
    # 600 A, 800 m2, neddragning: 25 + 6 + 12 = 43 -> Medium
    assert ns.score({"amps": 600, "area_m2": 800, "availability": "neddragning"}) == 43
    assert ns.level(43) == "Medium"
    # omstart, nothing else: 3 -> Low
    assert ns.score({"availability": "omstart"}) == 3 and ns.level(3) == "Low"
    # 1,500 A counts as 1 MW
    assert ns.score({"amps": 1500, "availability": "omstart"}) == 43


# ---- the agent run ------------------------------------------------------------------------------------
ARTICLE = ("<html><body><h1>Valmet stänger fabriken i Sundsvall</h1><p>Valmet lägger ner tillverkningen i "
           "Sundsvall. Fabriken på 12 000 kvadratmeter har en egen transformator.</p></body></html>")


class Web:
    """Google News feed -> RSS; st.nu -> the article; robots allow everything."""

    def __init__(self, rss=RSS):
        self.rss, self.calls = rss, []

    def __call__(self, url):
        self.calls.append(url)
        if url.startswith("https://news.google.com/rss/search"):
            return 200, self.rss.encode(), url
        if url.endswith("/robots.txt"):
            return 200, b"User-agent: *\nAllow: /\n", url
        if url == "https://news.google.com/rss/articles/AAA":
            return 200, ARTICLE.encode(), "https://www.st.nu/valmet"
        return 200, b"<p>(Google News page)</p>", url


class Model:
    def __init__(self):
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return json.dumps({"name": "Valmets tillverkning", "place": "Sundsvall", "kind": "Nedläggning",
                           "what": "Valmet lägger ner tillverkningen.", "power_text": "egen transformator",
                           "power_short": "Tung industri", "amps": None, "mw": 3, "power_words": True,
                           "heavy": True, "area_text": "12 000 kvadratmeter", "area_m2": 12000,
                           "availability": "nedlaggning", "status": "", "actor": "Valmet", "date": "2026-11-30"})


@pytest.fixture()
def session(monkeypatch):
    monkeypatch.setattr(news_run, "utcnow", lambda: datetime(2026, 12, 5, 6))
    news_run._robots.clear()
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        site = Site(match_key="sundsvall|x", city="Sundsvall", lat=62.39, lon=17.31, property_types=[])
        site.listings.append(Listing(url="https://example.invalid/1", source="t", full_text="", text_hash="",
                                     landlord="Valmet", first_seen=datetime(2026, 1, 1), last_seen=datetime(2026, 1, 1)))
        s.add(site)
        s.commit()
        yield s


def _run(session, **kw):
    kw.setdefault("rss", [])
    return news_run.run(session, phrases=["nedläggning fabrik"], delay=0, geocode=lambda q: None, **kw)


def test_run_stores_one_signal_with_place_zone_and_site(session, tmp_path):
    model = Model()
    log = _run(session, fetch=Web(), ask=model, out=tmp_path / "news.csv")
    assert (log.stories, log.judged, log.new_signals, log.llm_calls) == (1, 1, 1, 1)  # the data centre is filtered
    sig = session.query(NewsSignal).one()
    assert (sig.name, sig.lat, sig.grid_zone) == ("Valmets tillverkning", 62.39, "SE-SE2")  # placed by the stored town
    assert sig.mw is None and sig.area_m2 == 12000  # 3 MW isn't in the article: dropped
    assert sig.site_id == session.query(Site).one().id  # same landlord and town
    assert sig.score == 20 + 10 + 25 + 25 and sig.level == "High" and sig.source_url == "https://www.st.nu/valmet"
    assert "lägger ner tillverkningen" in model.prompts[0]  # the article text, not only the headline
    assert {a.outcome for a in session.query(NewsArticle)} == {"signal"}
    assert (tmp_path / "news.csv").read_text(encoding="utf-8-sig").splitlines()[1].startswith("80,High,Valmets")


def test_second_run_does_not_ask_the_model_again(session):
    _run(session, fetch=Web(), ask=Model())
    model = Model()
    log = _run(session, fetch=Web(), ask=model)
    assert model.prompts == [] and log.seen_before == 1 and session.query(NewsSignal).count() == 1


def test_new_outlet_for_a_known_story_adds_its_link(session):
    _run(session, fetch=Web(), ask=Model())
    more = RSS.replace("</channel>", """<item><title>Valmet stänger fabriken i Sundsvall nu - Dagbladet</title>
 <link>https://news.google.com/rss/articles/DDD</link><pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate>
 <source url="https://www.dagbladet.se">Dagbladet</source></item></channel>""")
    _run(session, fetch=Web(more), ask=Model())
    assert "https://news.google.com/rss/articles/DDD" in session.query(NewsSignal).one().sources


def test_same_company_and_place_within_14_days_is_one_signal(session):
    later = RSS.replace("Valmet stänger fabriken i Sundsvall - Sundsvalls Tidning", "Konkurs hotar Valmet - ST")
    _run(session, fetch=Web(), ask=Model())
    _run(session, fetch=Web(later.replace("AAA", "EEE").replace("BBB", "FFF")), ask=Model())
    assert session.query(NewsSignal).count() == 1


def test_model_says_null_is_remembered(session):
    log = _run(session, fetch=Web(), ask=lambda p: "null")
    assert log.new_signals == 0 and {a.outcome for a in session.query(NewsArticle)} == {"not_signal"}


def test_no_api_key_lists_candidates_only(session, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    log = _run(session, fetch=Web())
    assert log.judged == 0 and [c["title"] for c in log.candidates] == ["Valmet stänger fabriken i Sundsvall"]
    assert "ANTHROPIC_API_KEY" in log.problems[0]


def test_robots_disallow_means_headline_only(session):
    class NoRobots(Web):
        def __call__(self, url):
            if url.endswith("/robots.txt"):
                return 200, b"User-agent: *\nDisallow: /\n", url
            return super().__call__(url)
    model = Model()
    _run(session, fetch=NoRobots(), ask=model)
    assert "lägger ner tillverkningen" not in model.prompts[0]
    assert session.query(NewsArticle).first().had_text is False


def test_direct_feed_stories_are_judged_before_google_headlines(session):
    svt = RSS.replace("https://news.google.com/rss/articles/CCC", "https://www.svt.se/x").replace(
        "Nytt datacenter byggs i Sundsvall - DN", "Sågverket i Ånge läggs ner - DN")

    class Feeds(Web):
        def __call__(self, url):
            if url == "https://www.svt.se/nyheter/ekonomi/rss.xml":
                return 200, svt.encode(), url
            if url == "https://www.svt.se/x":
                return 200, b"<p>Sagverket i Ange laggs ner.</p>", url
            return super().__call__(url)
    model = Model()
    _run(session, fetch=Feeds(), ask=model, rss=["https://www.svt.se/nyheter/ekonomi/rss.xml"], limit=1)
    assert "https://www.svt.se/x" in model.prompts[0]


TAVILY = {"results": [
    {"url": "https://www.sverigesradio.se/artikel/spikfabriken", "title": "Spikfabriken i Gunnebo läggs ner",
     "content": "Simpson stänger fabriken", "published_date": "Thu, 03 Dec 2026 13:00:00 GMT",
     "raw_content": "Simpson Strong-Tie lägger ner spikfabriken i Gunnebo. Fabriken har en egen transformator."},
    {"url": "https://example.se/dc", "title": "Nytt datacenter i Gunnebo", "content": "", "published_date": None,
     "raw_content": ""},
]}


def test_tavily_search_replaces_google_and_gives_the_text(session):
    web, model, queries = Web(), Model(), []
    log = _run(session, fetch=web, ask=model, search=lambda q, days: queries.append((q, days)) or TAVILY)
    assert queries == [("nedläggning fabrik", 30)] and log.searches == 1
    assert not any("news.google.com/rss/search" in u for u in web.calls)  # no Google News feed
    assert "egen transformator" in model.prompts[0]  # Tavily's text, no fetch of the article
    assert not any("sverigesradio" in u for u in web.calls)
    item = ns.parse_tavily(TAVILY)[0]
    assert (item["source"], item["date"]) == ("sverigesradio.se", datetime(2026, 12, 3, 13))


def test_tavily_failure_keeps_the_feeds_going(session):
    def broken(q, days):
        raise OSError("HTTP 432 out of credits")
    log = _run(session, fetch=Web(), ask=Model(), search=broken, rss=["https://news.google.com/rss/search?q=x"])
    assert "Tavily search failed" in log.problems[0] and log.judged == 1


def test_company_key_ignores_legal_form():
    assert ns.company_key("Lyko Group AB (publ)") == ns.company_key("Lyko") == "lyko"
    assert ns.is_social("https://www.facebook.com/x") and not ns.is_social("https://www.svt.se/x")


def test_same_company_elsewhere_in_the_same_week_merges_and_keeps_the_placed_one(session):
    now = datetime(2026, 12, 5)
    log = news_run.RunLog()
    base = {"name": "Lyko tillverkning", "kind": "", "what": "", "power_text": "", "power_short": "", "amps": None,
            "mw": None, "power_words": False, "heavy": False, "area_text": "", "area_m2": None,
            "availability": "nedlaggning", "status": "", "date": "2026-12-02", "source_name": "", "lat": None,
            "lon": None}
    news_run.store(session, {**base, "actor": "Lyko", "place": "Göteborg och Stockholm",
                             "source_url": "https://www.facebook.com/p", "sources": ["https://www.facebook.com/p"]},
                   now, log)
    first = session.query(NewsSignal).one()
    assert first.flags == ["social_source"]
    news_run.store(session, {**base, "actor": "Lyko Group AB", "place": "Göteborg", "lat": 57.7, "lon": 11.97,
                             "source_url": "https://www.di.se/a", "sources": ["https://www.di.se/a"]}, now, log)
    sig = session.query(NewsSignal).one()
    assert (sig.place, sig.grid_zone, sig.source_url, sig.flags) == ("Göteborg", "SE-SE3", "https://www.di.se/a", [])


def test_consolidate_merges_stored_duplicates(session):
    now = datetime(2026, 12, 5)
    for actor, place in (("Lyko", "Göteborg och Stockholm"), ("Lyko Group AB", "Göteborg")):
        session.add(NewsSignal(key=f"{actor}|{place}", name="Lyko", place=place, actor=actor, availability="nedlaggning",
                               event_date="2026-12-02", sources=[place], score=25, level="Low",
                               first_seen=now, last_seen=now))
    session.commit()
    assert news_run.consolidate(session, now) == 1
    assert session.query(NewsSignal).one().sources == ["Göteborg och Stockholm", "Göteborg"]


def test_filter_reads_the_search_text_and_old_rejections_are_judged_again(session):
    quiet = {"results": [{"url": "https://www.sverigesradio.se/gunnebo", "title": "Tunga månader i spikfabriken i Gunnebo",
                          "content": "I våras kom beskedet", "published_date": "Thu, 03 Dec 2026 13:00:00 GMT",
                          "raw_content": "Spikfabriken i Gunnebo läggs ner och 80 förlorar jobbet."}]}
    session.add(NewsArticle(url="https://www.sverigesradio.se/gunnebo", title="x", outcome="not_signal",
                            prompt_version=None, fetched_at=datetime(2026, 12, 1)))
    session.commit()
    model = Model()
    log = _run(session, fetch=Web(), ask=model, search=lambda q, d: quiet)
    assert log.judged == 1 and "Spikfabriken i Gunnebo läggs ner" in model.prompts[0]
    assert session.query(NewsArticle).one().prompt_version == ns.PROMPT_VERSION
    assert _run(session, fetch=Web(), ask=model, search=lambda q, d: quiet).judged == 0


def test_news_signals_api_lists_and_hides_rejected(client, monkeypatch):
    from app import config
    from app.db import get_session
    from app.main import app
    s = next(app.dependency_overrides[get_session]())
    now = datetime(2026, 12, 5)
    for name, score in (("Gruvöns sågverk", 47), ("Lyko", 25)):
        s.add(NewsSignal(key=name, name=name, place="Grums", lat=59.35, lon=13.1, availability="neddragning",
                         sources=["https://a"], score=score, level=ns.level(score), first_seen=now, last_seen=now))
    s.commit()
    items = client.get("/api/news-signals").json()
    assert [i["name"] for i in items] == ["Gruvöns sågverk", "Lyko"] and items[0]["review"] == "new"
    assert client.post(f"/api/news-signals/{items[1]['id']}/review", json={"review": "rejected"}).status_code in (401, 403)
    monkeypatch.setattr(config, "ADMIN_TOKEN", "t")
    r = client.post(f"/api/news-signals/{items[1]['id']}/review", json={"review": "rejected"},
                    headers={"Authorization": "Bearer t"})
    assert r.status_code == 200
    assert [i["name"] for i in client.get("/api/news-signals").json()] == ["Gruvöns sågverk"]


# ---- bankruptcies (Bolagsverket, scraping/bankrupcyScraper) -------------------------------------------
from app.news import bankruptcies  # noqa: E402

SCRAPER_OUT = Path(__file__).resolve().parents[2] / "scraping" / "bankrupcyScraper" / "out"


def _towns(q):
    return [57.0, 15.0, "town"]


def test_bankruptcies_from_the_committed_scraper_output(session):
    if not (SCRAPER_OUT / "sites_2026-11-30.jsonl").exists():
        pytest.skip("scraper output not in the repo")
    report = bankruptcies.load(session, [SCRAPER_OUT], geocode=_towns)
    assert report.files == ["sites_2026-11-30.jsonl", "acquirable_2026-11-30_details.jsonl"]
    assert report.skipped_residential > 0 and report.new > 20
    sigs = session.query(NewsSignal).filter(NewsSignal.origin == "bolagsverket").all()
    assert all(s.org_number and s.lat for s in sigs)
    # Never a c/o name or contact hint; c/o, law firm and box addresses only at town level.
    assert not any("c/o" in f"{s.what} {s.note} {s.status}" for s in sigs)
    grimsrud = next(s for s in sigs if s.org_number == "556372-6065")
    assert grimsrud.flags == ["registered_address"] and grimsrud.place == "Strömstad" and grimsrud.level == "High"
    assert "Konkurs 2026-11-26" in grimsrud.what and "Maskiner: 3,5 MSEK" in grimsrud.what
    assert {"town_only"} in [set(s.flags) for s in sigs]
    again = bankruptcies.load(session, [SCRAPER_OUT], geocode=_towns)
    assert again.new == 0 and again.updated == report.new


def test_bankruptcy_merges_with_a_news_signal_about_the_same_company(session, tmp_path):
    now = datetime(2026, 11, 27)
    session.add(NewsSignal(key="leif grimsrud entreprenad ab|stromstad", name="Grimsrud", place="Strömstad",
                           actor="Leif Grimsrud Entreprenad AB", availability="konkurs", event_date="2026-11-27",
                           sources=["https://www.bohuslaningen.se/a"], score=25, level="Low", first_seen=now,
                           last_seen=now))
    session.commit()
    row = {"org_number": "5563726065", "org_number_formatted": "556372-6065",
           "name": "Leif Grimsrud Entreprenad Aktiebolag", "event_type": "BANKRUPTCY_DECLARED",
           "event_date": "2026-11-26", "footprint_class": "large", "city": "Strömstad", "lat": 58.95, "lon": 11.22,
           "address_source": "SCB"}
    (tmp_path / "sites_2026-12-07.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    report = bankruptcies.load(session, [tmp_path], geocode=_towns)
    assert report.merged_with_news == 1 and session.query(NewsSignal).count() == 1
    assert session.query(NewsSignal).one().org_number == "556372-6065"


def test_refresh_skips_an_unchanged_file(tmp_path):
    (tmp_path / bankruptcies.STAMP).write_text("Mon, 30 Nov 2026 02:58:06 GMT")
    calls = []
    msg = bankruptcies.refresh(tmp_path, tmp_path, run=lambda *a, **k: calls.append(a),
                               last_modified=lambda: "Mon, 30 Nov 2026 02:58:06 GMT")
    assert "unchanged" in msg and calls == []
