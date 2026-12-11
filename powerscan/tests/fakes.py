"""Test doubles: a fake HTTP session, a fake clock and a dict-backed fetcher."""
from __future__ import annotations


class FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"


class FakeSession:
    """Answers from a {url: (status, text) | [responses...]} map; records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        answer = self.routes.get(url, (404, ""))
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        return FakeResponse(*answer)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class DictFetcher:
    """Stands in for PoliteFetcher in adapter tests: pages come from a dict."""

    def __init__(self, pages, fail=()):
        self.pages = pages
        self.fail = set(fail)
        self.calls = []

    def robots_note(self, url):
        return "robots.txt read; pipeline paths allowed"

    def get(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise RuntimeError(f"boom at {url}")
        return self.pages.get(url)
