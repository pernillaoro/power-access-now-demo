"""Polite_Fetcher (Requirement 18): robots.txt, rate limits, backoff and bot-check stops.

`scraping/common.Polite` returns None for every failure, so it cannot tell a 429 from a
404. This fetcher keeps its approach (robots.txt read with our own User-Agent, a delay
between requests) and adds status-aware backoff, a per-host concurrency cap and
bot-check detection.
"""
from __future__ import annotations

import re
import threading
import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

# Markers of Cloudflare / CAPTCHA interstitials. Matching any of them stops the host.
BOT_CHECK = re.compile(
    r"cf-chl-|challenge-platform|cf-browser-verification|just a moment\.\.\.|"
    r"g-recaptcha|h-captcha|hcaptcha\.com|captcha-delivery|verify you are human|"
    r"attention required! \| cloudflare",
    re.IGNORECASE,
)
REFUSAL_CODES = {403, 429}


class SourceBlocked(RuntimeError):
    """The host refused us (3 consecutive 403/429) or showed a bot check. Stop the source."""


@dataclass
class _Host:
    robots: urllib.robotparser.RobotFileParser | None = None
    robots_note: str = ""
    semaphore: threading.BoundedSemaphore = field(default_factory=lambda: threading.BoundedSemaphore(5))
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_request: float = float("-inf")
    not_before: float = 0.0
    refusals: int = 0
    blocked: str = ""


class PoliteFetcher:
    def __init__(
        self,
        user_agent: str,
        *,
        min_interval_s: float = 0.5,
        max_concurrent_per_host: int = 5,
        timeout_s: float = 30.0,
        backoff_base_s: float = 2.0,
        max_refusals: int = 3,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if min_interval_s < 0.08:
            raise ValueError("min_interval_s must be at least 0.08 s (Requirement 18.4)")
        if not 1 <= max_concurrent_per_host <= 5:
            raise ValueError("max_concurrent_per_host must be 1–5 (Requirement 18.3)")
        self.user_agent = user_agent
        self.min_interval_s = min_interval_s
        self.max_concurrent = max_concurrent_per_host
        self.timeout_s = timeout_s
        self.backoff_base_s = backoff_base_s
        self.max_refusals = max_refusals
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Language": "sv-SE,sv;q=0.9"})
        self.clock = clock
        self.sleep = sleep
        self._hosts: dict[str, _Host] = {}
        self._hosts_lock = threading.Lock()
        self.requests_sent = 0

    # -- per-host bookkeeping -------------------------------------------------------
    def _host(self, url: str) -> tuple[str, _Host]:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        with self._hosts_lock:
            host = self._hosts.get(origin)
            if host is None:
                host = _Host(semaphore=threading.BoundedSemaphore(self.max_concurrent))
                self._hosts[origin] = host
        return origin, host

    def _read_robots(self, origin: str, host: _Host) -> None:
        """Fetch robots.txt once per host with our User-Agent (RFC 9309 semantics)."""
        parser = urllib.robotparser.RobotFileParser()
        try:
            response = self._raw_get(origin, host, origin + "/robots.txt")
        except requests.RequestException as exc:
            parser.disallow_all = True
            host.robots_note = f"robots.txt unreachable ({type(exc).__name__}); treated as disallow all"
        else:
            if response.status_code == 200:
                parser.parse(response.text.splitlines())
                host.robots_note = "robots.txt read; pipeline paths allowed"
            elif 400 <= response.status_code < 500:
                parser.parse([])
                host.robots_note = f"robots.txt HTTP {response.status_code}; no rules (allowed)"
            else:
                parser.disallow_all = True
                host.robots_note = f"robots.txt HTTP {response.status_code}; treated as disallow all"
        host.robots = parser

    def robots_note(self, url: str) -> str:
        """Read robots.txt for the host of `url` if needed and return the Coverage note (18.1)."""
        origin, host = self._host(url)
        with host.lock:
            if host.robots is None:
                self._read_robots(origin, host)
        return host.robots_note

    def allowed(self, url: str) -> bool:
        self.robots_note(url)
        _, host = self._host(url)
        return host.robots.can_fetch(self.user_agent, url)

    def _wait_turn(self, host: _Host) -> None:
        """Hold the host lock while waiting so requests to one host are spaced (18.4)."""
        with host.lock:
            now = self.clock()
            wait = max(host.last_request + self.min_interval_s, host.not_before) - now
            if wait > 0:
                self.sleep(wait)
            host.last_request = self.clock()

    def _raw_get(self, origin: str, host: _Host, url: str) -> requests.Response:
        with host.semaphore:
            self.requests_sent += 1
            return self.session.get(url, timeout=self.timeout_s)

    # -- public API -----------------------------------------------------------------
    def get(self, url: str) -> str | None:
        """Return the page text, or None when robots.txt disallows it or the page failed.

        Raises SourceBlocked after 3 consecutive 403/429 answers or on a bot-check page.
        """
        origin, host = self._host(url)
        if host.blocked:
            raise SourceBlocked(host.blocked)
        if not self.allowed(url):
            return None
        self._wait_turn(host)
        try:
            response = self._raw_get(origin, host, url)
        except requests.RequestException:
            return None
        text = response.text or ""
        if BOT_CHECK.search(text[:20000]) and response.status_code in (403, 429, 503, 200):
            if response.status_code != 200 or len(text) < 30000:
                host.blocked = f"bot check / CAPTCHA page at {url}; stopped (no bypass)"
                raise SourceBlocked(host.blocked)
        if response.status_code in REFUSAL_CODES:
            with host.lock:
                host.refusals += 1
                if host.refusals >= self.max_refusals:
                    host.blocked = f"HTTP {response.status_code} {host.refusals} times in a row; stopped"
                    raise SourceBlocked(host.blocked)
                delay = self.backoff_base_s * 2 ** (host.refusals - 1)
                host.not_before = self.clock() + delay
            return None
        with host.lock:
            host.refusals = 0
        if response.status_code != 200:
            return None
        if not response.encoding or response.encoding.lower() == "iso-8859-1":
            response.encoding = response.apparent_encoding or "utf-8"
        return response.text
