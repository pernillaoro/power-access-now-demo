"""The news agent: one run of docs/news-sources.md, stored in the database.

    python -m app.news.run                      # all of Sweden, last 30 days
    python -m app.news.run --place Sundsvall    # narrow every search phrase
    python -m app.news.run --no-llm             # no model: list the candidate stories only
    python -m app.news.run --limit 5            # send at most 5 stories to the model (testing)

Steps: per search phrase a Tavily news search (TAVILY_API_KEY; returns the article text),
else Google News RSS (headlines only); SVT's feeds (+ --rss feeds) -> group the same story ->
keyword filter -> skip stories judged before (news_articles) -> read the article where
robots.txt allows -> model extracts one signal or null -> figures not in the article are
dropped -> place (known town of a stored site, else Nominatim) and grid zone -> merge
with the same company and place within 14 days -> score -> news_signals.

Runs daily on the server (deploy/daily.sh, a systemd timer). Needs ANTHROPIC_API_KEY;
NEWS_LLM_MODEL picks the model. Writes output/news_signals_YYYY-MM-DD.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import config
from app.carbon.zones import zone_for
from app.models import NewsArticle, NewsSignal, Site
from app.news import signals as ns
from app.power.ingest import fold
from app.power.master_sheet import USER_AGENT, nominatim

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("NEWS_LLM_MODEL", "claude-haiku-5-5")
OUTPUT_DIR = config.DATA_DIR.parent / "output"
FEED_DELAY_S = 1.0

Searcher = Callable[[str, int], dict]  # (query, days) -> Tavily's JSON reply
# Injected in tests: url -> (status, body, final url); prompt -> reply text; place -> [lat, lon, precision] | None
Fetcher = Callable[[str], tuple[int, bytes, str]]
Asker = Callable[[str], str]
Geocoder = Callable[[str], list | None]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- network (real implementations) -----------------------------------------------------------------
def http_fetch(url: str) -> tuple[int, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "sv-SE,sv;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, b"", url
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b"", url


def anthropic_ask(prompt: str) -> str:
    body = json.dumps({"model": MODEL, "max_tokens": 1024, "messages": [{"role": "user", "content": prompt}]})
    req = urllib.request.Request(ANTHROPIC_URL, data=body.encode(), method="POST", headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
        "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        reply = json.loads(r.read().decode())
    return "".join(b.get("text", "") for b in reply.get("content", []))


def tavily_search(query: str, days: int) -> dict:
    body = json.dumps({"query": query, "topic": "news", "days": days, "max_results": 10, "include_raw_content": True})
    req = urllib.request.Request(ns.TAVILY_URL, data=body.encode(), method="POST", headers={
        "Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


_robots: dict[str, urllib.robotparser.RobotFileParser] = {}


def allowed(url: str, fetch: Fetcher) -> bool:
    parts = urllib.parse.urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        status, body, _ = fetch(base + "/robots.txt")
        rp.parse(body.decode("utf-8", "replace").splitlines() if status == 200 else [])
        _robots[base] = rp
    return _robots[base].can_fetch(USER_AGENT, url)


def article_text(url: str, fetch: Fetcher) -> tuple[str, str]:
    """(final url, text). Google News links often don't lead to the article without
    JavaScript: then the text is empty and the model sees the headline only."""
    status, body, final = fetch(url)
    host = urllib.parse.urlsplit(final).netloc
    if status != 200 or "news.google." in host or not allowed(final, fetch):
        return final, ""
    return final, ns.html_to_text(body.decode("utf-8", "replace"))[:12000]


# ---- the run -----------------------------------------------------------------------------------------
@dataclass
class RunLog:
    feeds: int = 0
    searches: int = 0
    items: int = 0
    stories: int = 0
    seen_before: int = 0
    judged: int = 0
    new_signals: int = 0
    merged: int = 0
    llm_calls: int = 0
    problems: list[str] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)

    def text(self) -> str:
        lines = [f"Tavily searches: {self.searches} · feeds: {self.feeds} · items: {self.items} · distinct stories passing the filter: {self.stories}",
                 f"Judged before: {self.seen_before} · judged now: {self.judged} (model calls: {self.llm_calls})",
                 f"New signals: {self.new_signals} · merged into earlier signals: {self.merged}"]
        lines += [f"Problem: {p}" for p in self.problems]
        return "\n".join(lines)


def collect(fetch: Fetcher, phrases: list[str], places: list[str] | None, rss: list[str], log: RunLog,
            delay: float = FEED_DELAY_S, search: Searcher | None = None, days: int = 30) -> list[dict]:
    queries = [f"{p} {place}" if place else p for p in phrases for place in (places or [None])]
    items: list[dict] = []
    if search:
        for q in queries:
            try:
                got = ns.parse_tavily(search(q, days))
            except Exception as e:  # noqa: BLE001 – out of credits, network: carry on with the feeds
                log.problems.append(f"Tavily search failed ({e}): {q}")
                continue
            log.searches += 1
            items += got
        queries = []
    urls = [(ns.google_news_url(q), "Google News") for q in queries]
    urls += [(u, "SVT" if "svt.se" in u else urllib.parse.urlsplit(u).netloc) for u in rss]
    for url, name in urls:
        status, body, _ = fetch(url)
        log.feeds += 1
        if status != 200:
            log.problems.append(f"feed HTTP {status}: {url}")
            continue
        try:
            items += ns.parse_rss(body, name)
        except Exception as e:  # noqa: BLE001 – a broken feed must not stop the run
            log.problems.append(f"feed not RSS ({e}): {url}")
        time.sleep(delay)
    return items


class Places:
    """Coordinates for a place name: a stored site's town first (no network), then Nominatim."""

    def __init__(self, session: Session, geocode: Geocoder):
        self.geocode, self.cache = geocode, {}
        for city, lat, lon in session.execute(select(Site.city, Site.lat, Site.lon).where(Site.lat.is_not(None))):
            self.cache.setdefault(fold(city), [lat, lon, "town"]) if city else None

    def __call__(self, place: str) -> tuple[float | None, float | None]:
        key = fold(place)
        if key and key not in self.cache:
            try:
                self.cache[key] = self.geocode(place)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                self.cache[key] = None
        hit = self.cache.get(key)
        return (hit[0], hit[1]) if hit else (None, None)


def matching_site(session: Session, s: dict) -> int | None:
    """A stored site in the same town whose landlord is the signal's company."""
    actor, place = fold(s.get("actor")), fold(s.get("place"))
    if not actor or not place:
        return None
    for site in session.scalars(select(Site).options(selectinload(Site.listings))):
        if fold(site.city) == place and any(fold(l.landlord) == actor for l in site.listings if l.landlord):
            return site.id
    return None


def same_event(a: NewsSignal, company: str, place: str, day: str | None) -> bool:
    """Same company (legal form ignored) within 14 days, wherever the article placed it;
    without a company, the same name and place."""
    if ns._days_apart(a.event_date or "", day or "") > ns.SAME_EVENT_DAYS:
        return False
    if company:
        return ns.company_key(a.actor or a.name) == company
    return a.key == place


def signal_flags(sources: list[str], had_text: bool) -> list[str]:
    flags = []
    if sources and all(ns.is_social(u) for u in sources):
        flags.append("social_source")
    if not had_text:
        flags.append("headline_only")
    return flags


def merge_into(keep: NewsSignal, other: dict | NewsSignal, now: datetime) -> None:
    get = other.get if isinstance(other, dict) else lambda k, d=None: getattr(other, k, d)
    keep.sources = list(dict.fromkeys((keep.sources or []) + (get("sources") or [])))
    if keep.lat is None and get("lat") is not None:  # take the place that could be put on the map
        keep.place, keep.lat, keep.lon = get("place"), get("lat"), get("lon")
        keep.grid_zone = zone_for(keep.lat, keep.lon)
    if ns.is_social(keep.source_url) and get("source_url") and not ns.is_social(get("source_url")):
        keep.source_url, keep.source_name = get("source_url"), get("source_name")
    flags = set(keep.flags or [])
    if "headline_only" in flags and "headline_only" not in (get("flags") or []):
        flags.discard("headline_only")
    if not all(ns.is_social(u) for u in keep.sources):
        flags.discard("social_source")
    keep.flags = sorted(flags)
    keep.last_seen = now


def store(session: Session, s: dict, now: datetime, log: RunLog, had_text: bool = True) -> NewsSignal:
    key = ns.signal_key(s)
    company = ns.company_key(s.get("actor") or s.get("name"))
    s["flags"] = signal_flags(s["sources"], had_text)
    for old in session.scalars(select(NewsSignal).order_by(NewsSignal.id)):
        if same_event(old, company, key, s["date"]):
            merge_into(old, s, now)
            log.merged += 1
            return old
    sig = NewsSignal(
        key=key, name=s["name"], place=s["place"], lat=s.get("lat"), lon=s.get("lon"),
        grid_zone=zone_for(s.get("lat"), s.get("lon")), kind=s["kind"] or None, what=s["what"],
        power_text=s["power_text"], power_short=s["power_short"], amps=s["amps"], mw=s["mw"],
        power_words=s["power_words"], heavy=s["heavy"], area_text=s["area_text"], area_m2=s["area_m2"],
        availability=s["availability"], status=s["status"], actor=s["actor"], event_date=s["date"] or None,
        source_name=s["source_name"], source_url=s["source_url"], sources=s["sources"],
        score=ns.score(s), level=ns.level(ns.score(s)), site_id=matching_site(session, s),
        flags=s["flags"], first_seen=now, last_seen=now)
    session.add(sig)
    session.flush()
    log.new_signals += 1
    return sig


def consolidate(session: Session, now: datetime) -> int:
    """Merge stored signals about the same event (e.g. 'Lyko Group AB' in Göteborg and 'Lyko'
    in 'Göteborg och Stockholm'): the first one stays, the other's links and articles move to it."""
    merged = 0
    signals = list(session.scalars(select(NewsSignal).order_by(NewsSignal.id)))
    for sig in signals:  # stored before flags existed
        if sig.flags is None:
            sig.flags = signal_flags(sig.sources or [], had_text=True)
    gone: set[int] = set()
    for i, keep in enumerate(signals):
        if keep.id in gone:
            continue
        company = ns.company_key(keep.actor or keep.name)
        for other in signals[i + 1:]:
            if other.id in gone or not same_event(other, company, keep.key, keep.event_date):
                continue
            merge_into(keep, other, now)
            keep.score, keep.level = max(keep.score, other.score), ns.level(max(keep.score, other.score))
            for a in session.scalars(select(NewsArticle).where(NewsArticle.signal_id == other.id)):
                a.signal_id = keep.id
            session.flush()
            session.delete(other)
            gone.add(other.id)
            merged += 1
    return merged


def run(session: Session, *, fetch: Fetcher = http_fetch, ask: Asker | None = None, geocode: Geocoder = nominatim,
        search: Searcher | None = None,
        phrases: list[str] | None = None, places: list[str] | None = None, rss: list[str] | None = None, days: int = 30,
        limit: int | None = None, no_llm: bool = False, out: Path | None = None, delay: float = FEED_DELAY_S) -> RunLog:
    log = RunLog()
    if ask is None and not no_llm:
        if not os.getenv("ANTHROPIC_API_KEY"):
            log.problems.append("ANTHROPIC_API_KEY is not set: candidates listed, nothing judged")
            no_llm = True
        ask = anthropic_ask

    # 1-3. Fetch, group, filter
    feeds = ns.DIRECT_FEEDS if rss is None else rss
    if search is None and os.getenv("TAVILY_API_KEY"):
        search = tavily_search
    items = collect(fetch, ns.SEARCH_PHRASES if phrases is None else phrases, places, list(feeds), log, delay,
                    search, days)
    cutoff = utcnow() - timedelta(days=days)
    items = [i for i in items if i["date"] is None or i["date"] >= cutoff]
    log.items = len(items)
    # The filter reads the article too when the search gave it ("spikfabriken i Gunnebo" only
    # says "läggs ner" in the text).
    stories = [s for s in ns.dedupe_articles(items)
               if ns.passes_filter(f"{s['title']} {s['summary']} {(s.get('text') or '')[:3000]}")]
    log.stories = len(stories)

    # Stories judged in an earlier run: only add their new links to the signal they gave.
    known = {a.url: a for a in session.scalars(select(NewsArticle).where(
        NewsArticle.url.in_([u for s in stories for u in s["sources"]])))}
    now = utcnow()
    fresh = []
    def settled(a: NewsArticle) -> bool:  # a rejection by an older prompt gets one more look
        return a.outcome in ("signal", "same_story") or (a.prompt_version or 1) >= ns.PROMPT_VERSION

    for story in stories:
        seen = [known[u] for u in story["sources"] if u in known]
        if not seen or not any(settled(a) for a in seen):
            fresh.append(story)
            continue
        log.seen_before += 1
        sig_id = next((a.signal_id for a in seen if a.signal_id), None)
        for u in story["sources"]:
            if u not in known:
                session.add(NewsArticle(url=u, title=story["title"], source=story["source"], published=story["date"],
                                        outcome="same_story", signal_id=sig_id, fetched_at=now))
        if sig_id:
            sig = session.get(NewsSignal, sig_id)
            sig.sources = list(dict.fromkeys((sig.sources or []) + [u for u in story["sources"] if u.startswith("https://")]))
            sig.last_seen = now

    if no_llm:
        log.candidates = [{"date": s["date"].strftime("%Y-%m-%d") if s["date"] else "", "title": s["title"],
                           "source": s["source"], "signal_words": ", ".join(ns.signal_kinds(f"{s['title']} {s['summary']}")),
                           "url": s["url"]} for s in fresh]
        session.commit()
        return log

    # 4-7. Read, extract, place, merge, score. Stories that link straight to the article
    # first: with the text the model can name the site; a headline rarely can.
    fresh.sort(key=lambda s: "news.google." in s["url"])
    where = Places(session, geocode)
    for story in fresh[:limit] if limit else fresh:
        final_url, text = (story["url"], story["text"]) if story.get("text") else article_text(story["url"], fetch)
        body = text or story["summary"]
        source_text = f"{story['title']}\n{body}"
        outcome, sig = "not_signal", None
        if text and not ns.passes_filter(source_text[:3000]):
            outcome = "filtered"  # the full article turned out to be about something else
        else:
            prompt = ns.PROMPT.format(title=story["title"], date=story["date"] or "", source_name=story["source"],
                                      url=final_url, text=body or "(only the headline is available)")
            try:
                log.llm_calls += 1
                raw = ns.parse_llm_json(ask(prompt))
            except Exception as e:  # noqa: BLE001 – retried next run (the story isn't stored)
                log.problems.append(f"model call failed ({e}): {story['url']}")
                continue
            s = ns.clean_signal(raw, story, final_url, source_text) if raw else None
            if raw and s is None:
                outcome = "invalid"
            if s:
                s["lat"], s["lon"] = where(s["place"])
                sig, outcome = store(session, s, now, log, had_text=bool(text)), "signal"
        log.judged += 1
        for u in story["sources"]:
            a = known.get(u) or NewsArticle(url=u)
            session.add(a)
            a.final_url = final_url if u == story["url"] else None
            a.title, a.source, a.published, a.had_text = story["title"], story["source"], story["date"], bool(text)
            a.outcome, a.signal_id, a.prompt_version = outcome, sig.id if sig else None, ns.PROMPT_VERSION
            a.fetched_at = now
        session.commit()
    log.merged += consolidate(session, now)
    session.commit()
    if out:
        write_csv(session, out)
    return log


CSV_COLUMNS = ["score", "level", "name", "place", "kind", "availability", "what", "power_text", "power_short",
               "amps", "mw", "power_words", "heavy", "area_text", "area_m2", "status", "actor", "event_date",
               "lat", "lon", "grid_zone", "site_id", "review", "flags", "source_name", "source_url", "sources",
               "first_seen", "last_seen"]


def write_csv(session: Session, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = session.scalars(select(NewsSignal).order_by(NewsSignal.score.desc(), NewsSignal.event_date.desc())).all()
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_COLUMNS)
        for r in rows:
            w.writerow(["; ".join(v) if isinstance(v := getattr(r, c), list) else ("" if v is None else v)
                        for c in CSV_COLUMNS])
    return len(rows)


def main() -> None:
    from app.db import Base, SessionLocal, add_missing_columns, engine

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--place", nargs="+", metavar="NAME", help="Narrow each search phrase to these places")
    ap.add_argument("--phrases", nargs="+", help="Override the search phrases")
    ap.add_argument("--rss", nargs="+", default=[], metavar="URL", help="Extra RSS feeds besides SVT's (press releases, local news)")
    ap.add_argument("--no-google", action="store_true", help="Skip Google News; read only the direct feeds")
    ap.add_argument("--days", type=int, default=30, help="Keep items from the last N days (default 30)")
    ap.add_argument("--limit", type=int, help="Send at most N stories to the model")
    ap.add_argument("--no-llm", action="store_true", help="List the candidate stories; judge nothing")
    args = ap.parse_args()

    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    with SessionLocal() as session:
        log = run(session, phrases=[] if args.no_google else args.phrases, places=args.place,
                  rss=ns.DIRECT_FEEDS + args.rss, days=args.days, limit=args.limit,
                  no_llm=args.no_llm, out=OUTPUT_DIR / f"news_signals_{date.today().isoformat()}.csv")
    print(log.text())
    for c in log.candidates:
        print(f"  {c['date']}  {c['title']}  ({c['source']}; {c['signal_words']})")
    if log.problems and not (log.judged or log.candidates):
        sys.exit(1)


if __name__ == "__main__":
    main()
