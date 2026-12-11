"""News signals: places where a large electricity user is closing, going bankrupt or
cutting back, so grid capacity may free up for a ~1 MW data centre.

The pure steps of docs/news-sources.md (parse, group, filter, prompt, validate, score),
first written as scraping/news_signals.py. Fetching, the LLM call, geocoding and storage
are in app/news/run.py, which runs on a timer on the server.
"""
from __future__ import annotations

import json
import math
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

from app.power.ingest import fold

# --------------------------------------------------------------------------
# Section 1 and 3 of the brief: what to search for, what to keep, what to drop
# --------------------------------------------------------------------------
SEARCH_PHRASES = [
    '"läggs ner" fabrik',
    "nedläggning fabrik",
    '"stänger fabriken"',
    '"avvecklar produktionen"',
    "konkurs industri",
    "konkurs tillverkning",
    "varsel produktion",
    '"flyttar produktionen"',
    "industrifastighet säljs",
    '"säljer fabriken"',
    '"investeringen stoppas"',
]

# Signal words (regex stems) per kind. A trailing \w* lets "konkurs" match "konkursen".
SIGNAL_WORDS = {
    "Nedläggning": [r"nedläggning\w*", r"läggs ner", r"läggs ned", r"stänger fabriken", r"avvecklar produktionen",
                    r"avveckl\w*", r"stäng\w* (?:ner|ned)"],
    "Konkurs": [r"konkurs\w*", r"konkursförvaltare\w*", r"rekonstruktion\w*"],
    "Neddragning": [r"varsel\w*", r"varslar", r"neddragning\w*", r"flyttar produktionen", r"minskar kapaciteten"],
    "Till salu": [r"industrifastighet\w* säljs", r"säljer fabriken", r"avyttra\w*"],
    "Projekt stoppas": [r"projektet läggs ner", r"investeringen stoppas", r"drar sig ur"],
}
EXCLUDE_WORDS = [r"datacent\w*", r"datahall\w*", r"serverhall\w*", r"expanderar", r"nyanställ\w*", r"bygger ut"]

SIGNAL_RE = {k: re.compile(r"(?<!\w)(?:" + "|".join(v) + r")(?!\w)", re.I) for k, v in SIGNAL_WORDS.items()}
EXCLUDE_RE = re.compile(r"(?<!\w)(?:" + "|".join(EXCLUDE_WORDS) + r")(?!\w)", re.I)

KINDS = {"Konkurs", "Nedläggning", "Neddragning", "Till salu", "Ledig lokal", "Nyproduktion", "Mark"}
AVAILABILITY = {"konkurs", "nedlaggning", "neddragning", "till_salu", "ledig", "nyproduktion", "omstart"}

FIELDS = [
    "name", "place", "lat", "lon", "kind", "what", "power_text", "power_short", "amps", "mw",
    "power_words", "heavy", "area_text", "area_m2", "availability", "status", "actor", "date",
    "source_name", "source_url", "first_seen", "score", "level", "sources",
]

# Feeds whose links go straight to the article (Google News links usually don't, so the
# model sees only the headline). SVT's business feed and its 21 regional news feeds,
# checked 2026-12-05: robots.txt allows reading the articles. The keyword filter picks the
# few closure and bankruptcy stories out of everything else.
SVT_REGIONS = ["blekinge", "dalarna", "gavleborg", "halland", "helsingborg", "jamtland", "jonkoping", "norrbotten",
               "orebro", "ost", "skane", "smaland", "sodertalje", "stockholm", "sormland", "uppsala", "varmland",
               "vast", "vasterbotten", "vasternorrland", "vastmanland"]
DIRECT_FEEDS = ["https://www.svt.se/nyheter/ekonomi/rss.xml"] + [
    f"https://www.svt.se/nyheter/lokalt/{r}/rss.xml" for r in SVT_REGIONS]

TAVILY_URL = "https://api.tavily.com/search"

GOOGLE_NEWS = "https://news.google.com/rss/search?q={q}&hl=sv&gl=SE&ceid=SE:sv"
SAME_EVENT_DAYS = 14

# --------------------------------------------------------------------------
# Step 1: fetch
# --------------------------------------------------------------------------
def _text(el, tag: str) -> str:
    child = el.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse_rss(xml: bytes | str, feed_name: str = "") -> list[dict]:
    """RSS 2.0 items -> {title, url, date, source, summary}. Google News titles end in ' - Outlet'."""
    root = ET.fromstring(xml)
    items = []
    for it in root.iter("item"):
        title = _text(it, "title")
        source = _text(it, "source") or feed_name
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        try:
            dt = parsedate_to_datetime(_text(it, "pubDate"))
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
        except (TypeError, ValueError):
            dt = None
        items.append({
            "title": title,
            "url": _text(it, "link"),
            "date": dt,
            "source": source,
            "summary": html_to_text(_text(it, "description")),
        })
    return items


def parse_tavily(reply: dict) -> list[dict]:
    """Tavily news results -> the same items as parse_rss, plus 'text' (the article, when Tavily read it)."""
    items = []
    for r in reply.get("results") or []:
        url = r.get("url") or ""
        try:
            dt = parsedate_to_datetime(r.get("published_date") or "")
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
        except (TypeError, ValueError):
            dt = None
        items.append({"title": (r.get("title") or "").strip(), "url": url, "date": dt,
                      "source": urllib.parse.urlsplit(url).netloc.removeprefix("www."),
                      "summary": (r.get("content") or "").strip(), "text": (r.get("raw_content") or "")[:12000]})
    return items


def google_news_url(phrase: str, place: str | None = None) -> str:
    q = f"{phrase} {place}" if place else phrase
    return GOOGLE_NEWS.format(q=urllib.parse.quote(q))


# --------------------------------------------------------------------------
# Step 2: deduplicate articles about the same event (before the LLM, by title)
# --------------------------------------------------------------------------
STOPWORDS = set("i på av och att för med som till om en ett det den de är har från efter vid nu nya kan ska".split())


def title_words(title: str) -> set[str]:
    return {w for w in fold(title).split() if len(w) > 2 and w not in STOPWORDS}


def same_story(a: dict, b: dict, threshold: float = 0.5) -> bool:
    if a["date"] and b["date"] and abs(a["date"] - b["date"]) > timedelta(days=SAME_EVENT_DAYS):
        return False
    wa, wb = title_words(a["title"]), title_words(b["title"])
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= threshold


def dedupe_articles(items: list[dict]) -> list[dict]:
    """Group near-identical headlines; keep the earliest item, with every URL in 'sources'."""
    items = sorted(items, key=lambda i: i["date"] or datetime.max)
    kept: list[dict] = []
    seen_urls: set[str] = set()
    for it in items:
        if it["url"] in seen_urls:
            continue
        seen_urls.add(it["url"])
        for k in kept:
            if same_story(k, it):
                k["sources"].append(it["url"])
                break
        else:
            kept.append({**it, "sources": [it["url"]]})
    return kept


# --------------------------------------------------------------------------
# Step 3: cheap filter
# --------------------------------------------------------------------------
def signal_kinds(text: str) -> list[str]:
    return [k for k, rx in SIGNAL_RE.items() if rx.search(text)]


def passes_filter(text: str) -> bool:
    return bool(signal_kinds(text)) and not EXCLUDE_RE.search(text)


# --------------------------------------------------------------------------
# Article text
# --------------------------------------------------------------------------
class _Paragraphs(HTMLParser):
    """Collect text inside <p>/<h1>/<h2>, skipping scripts and styles."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._depth = 0
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag in ("p", "h1", "h2"):
            self._depth += 1
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        elif tag in ("p", "h1", "h2") and self._depth:
            self._depth -= 1

    def handle_data(self, data):
        if self._depth and not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    if "<" not in html:
        return html.strip()
    p = _Paragraphs()
    p.feed(html)
    text = "".join(p.parts) if p.parts else re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


# --------------------------------------------------------------------------
# Step 4: extract with an LLM (prompt from section 6 of the brief)
# --------------------------------------------------------------------------
# Raise when PROMPT changes in a way that should re-judge stories it rejected before.
PROMPT_VERSION = 2

PROMPT = """You read Swedish news articles for a project that looks for physical sites in
Sweden where a large electricity user is closing, going bankrupt or cutting back, so
that grid capacity may free up for a ~1 MW data centre.

Return null if the article is not about such a site, or if it is about a data centre,
an expanding company, offices, shops, homes, or a site outside Sweden.

Otherwise return one JSON object with exactly these fields:
name, place, kind, what, power_text, power_short, amps, mw, power_words, heavy,
area_text, area_m2, availability, status, actor, date, source_name, source_url.

Rules:
- Use only facts stated in the article. Unknown values are null or "".
- power_text quotes the article's own words about electricity, or is
  "Ingen eluppgift i källan".
- heavy is true only for heavy industry or very large users without a stated figure.
- availability is "omstart" if a new owner restarts the site or the capacity is
  being booked again.
- Layoffs (varsel) or production moving away at a factory, mill, plant or other
  industrial site in Sweden count: availability "neddragning", or "nedlaggning" if
  the site closes.
- kind is one of: Konkurs, Nedläggning, Neddragning, Till salu, Ledig lokal, Nyproduktion, Mark.
- availability is one of: konkurs, nedlaggning, neddragning, till_salu, ledig, nyproduktion, omstart.
- date is YYYY-MM-DD.
- Write text values in Swedish.
- Answer with the JSON object or null only, no other text.

Article:
{title}
{date}
{source_name}
{url}
{text}"""


def parse_llm_json(reply: str) -> dict | None:
    reply = reply.strip()
    reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply)
    if reply in ("null", ""):
        return None
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _num(v) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(str(v).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _stated(value: float | None, source_text: str) -> float | None:
    """Keep a figure only if its digits appear in the source (guards against guessed numbers)."""
    if value is None:
        return None
    shown = f"{value:g}"  # 1500.0 -> "1500", 2.5 -> "2.5"
    plain = re.sub(r"(?<=\d)[\s\u00a0](?=\d{3}\b)", "", source_text)  # "10 000" -> "10000"
    for form in {shown, shown.replace(".", ",")}:
        if re.search(r"(?<![\d.,])" + re.escape(form) + r"(?![\d]|[.,]\d)", plain):
            return value
    return None


def clean_signal(raw: dict, item: dict, final_url: str, source_text: str) -> dict | None:
    """Validate the model's object against the schema. Returns None if it can't be used."""
    s = {f: raw.get(f) for f in FIELDS if f in raw}
    for f in ("name", "place", "kind", "what", "power_text", "power_short", "area_text",
              "availability", "status", "actor", "date", "source_name", "source_url"):
        s[f] = str(s.get(f) or "").strip()
    if not s["name"] or not s["place"]:
        return None
    if s["kind"] not in KINDS:
        s["kind"] = ""
    if s["availability"] not in AVAILABILITY:
        return None
    s["amps"] = _stated(_num(s.get("amps")), source_text)
    s["mw"] = _stated(_num(s.get("mw")), source_text)
    s["area_m2"] = _stated(_num(s.get("area_m2")), source_text)
    s["power_words"] = raw.get("power_words") is True
    s["heavy"] = raw.get("heavy") is True
    s["power_text"] = s["power_text"] or "Ingen eluppgift i källan"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s["date"]):
        s["date"] = item["date"].strftime("%Y-%m-%d") if item["date"] else ""
    s["source_name"] = s["source_name"] or item["source"]
    url = final_url if final_url.startswith("https://") else item["url"]
    s["source_url"] = url if url.startswith("https://") else ""
    s["sources"] = [u for u in item["sources"] if u.startswith("https://")]
    return s


# --------------------------------------------------------------------------
# Steps 5-6 (geocode, match against stored sites and signals) are in run.py
# --------------------------------------------------------------------------
def signal_key(s: dict) -> str:
    return f"{fold(s.get('actor') or s.get('name'))}|{fold(s.get('place'))}"


LEGAL_WORDS = {"ab", "publ", "aktiebolag", "group", "groups", "holding", "sverige", "sweden", "i", "konkurs",
               "ek", "for", "hb", "kb", "as", "asa", "oy", "gmbh", "ltd", "inc", "koncernen"}


def company_key(name: str | None) -> str:
    """'Lyko Group AB (publ)' -> 'lyko': the company without legal form, for matching."""
    return " ".join(w for w in fold(name).split() if w not in LEGAL_WORDS)


SOCIAL_HOSTS = ("facebook.com", "instagram.com", "x.com", "twitter.com", "linkedin.com", "tiktok.com", "youtube.com")


def is_social(url: str | None) -> bool:
    host = urllib.parse.urlsplit(url or "").netloc.lower()
    return any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS)


def _days_apart(a: str, b: str) -> int:
    try:
        return abs((datetime.fromisoformat(a[:10]) - datetime.fromisoformat(b[:10])).days)
    except ValueError:
        return 0


# --------------------------------------------------------------------------
# Step 7: score (section 7 of the brief)
# --------------------------------------------------------------------------
AMPS_TO_KW = 0.4 * math.sqrt(3) * 0.95  # ≈ 0.66 kW per ampere at 400 V, cos φ 0.95
AVAILABILITY_POINTS = {"konkurs": 25, "nedlaggning": 25, "ledig": 20, "till_salu": 20,
                       "neddragning": 12, "nyproduktion": 8, "omstart": 3}


def score(s: dict) -> int:
    kw = max((s.get("mw") or 0) * 1000, (s.get("amps") or 0) * AMPS_TO_KW)
    if kw >= 1500 * AMPS_TO_KW or (s.get("mw") or 0) >= 1:  # 1 MW / about 1,500 A
        power = 40
    elif kw >= 500 * AMPS_TO_KW:
        power = 25
    elif kw >= 250 * AMPS_TO_KW:
        power = 15
    elif s.get("heavy") and not kw:
        power = 20
    else:
        power = 0
    power = min(50, power + (10 if s.get("power_words") else 0))

    area = s.get("area_m2")
    if area is None:
        size = 15 if s.get("heavy") else 0
    else:
        size = 25 if area >= 10000 else 18 if area >= 4000 else 12 if area >= 1500 else 6 if area >= 500 else 2

    return power + size + AVAILABILITY_POINTS.get(s.get("availability") or "", 0)


def level(points: int) -> str:
    return "High" if points >= 60 else "Medium" if points >= 35 else "Low"


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
