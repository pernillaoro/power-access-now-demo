"""Text_Cleaner (Requirement 7): reduce a listing page to its own description text.

Pure functions, no I/O apart from reading the filename regex from config/rules.yaml once.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

import yaml

_RULES = Path(__file__).resolve().parent.parent / "config" / "rules.yaml"

# Req 7.1: always removed, with everything inside them.
DROP_TAGS = frozenset({"script", "style", "nav", "header", "footer", "aside", "noscript"})

# Elements without an end tag; never pushed on the open-element stack.
VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
})

# Tags that separate words visually. A space is emitted at their boundaries so text in
# adjacent blocks does not run together ("800 A</p><p>Lager" -> "800 A Lager"). Inline
# tags such as <b>/<span> emit nothing, so "1 <b>600</b> A" stays "1 600 A".
BREAK_TAGS = frozenset({
    "address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "fieldset",
    "figcaption", "figure", "form", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li",
    "main", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "ul",
})

_SELECTOR_PART = re.compile(r"([.#]?)([\w-]+)")


def _load_filename_regex() -> re.Pattern[str]:
    rules = yaml.safe_load(_RULES.read_text(encoding="utf-8"))
    return re.compile(rules["regex"]["filename"], re.IGNORECASE)


FILENAME_RE = _load_filename_regex()


def _collapse(text: str) -> str:
    return " ".join(text.split())


class _Selector:
    """A simple compound selector: optional tag, then any `.class` / `#id` parts.

    Examples: `section`, `.similar-objects`, `#related`, `div.card.other`.
    """

    def __init__(self, spec: str):
        spec = spec.strip()
        self.tag: str | None = None
        self.classes: set[str] = set()
        self.id: str | None = None
        pos = 0
        for m in _SELECTOR_PART.finditer(spec):
            if m.start() != pos:
                raise ValueError(f"unsupported selector: {spec!r}")
            prefix, name = m.groups()
            if prefix == ".":
                self.classes.add(name)
            elif prefix == "#":
                self.id = name
            elif pos == 0:
                self.tag = name.lower()
            else:
                raise ValueError(f"unsupported selector: {spec!r}")
            pos = m.end()
        if pos != len(spec) or pos == 0:
            raise ValueError(f"unsupported selector: {spec!r}")

    def matches(self, tag: str, attrs: dict[str, str]) -> bool:
        if self.tag is not None and tag != self.tag:
            return False
        if self.id is not None and attrs.get("id") != self.id:
            return False
        if self.classes and not self.classes <= set(attrs.get("class", "").split()):
            return False
        return True


class _Cleaner(HTMLParser):
    def __init__(self, selectors: list[_Selector]):
        super().__init__(convert_charrefs=True)
        self.selectors = selectors
        self.stack: list[tuple[str, bool]] = []  # (tag, inside a dropped element)
        self.parts: list[str] = []

    def _dropped(self) -> bool:
        return bool(self.stack) and self.stack[-1][1]

    def _drops(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in DROP_TAGS:
            return True
        if not self.selectors:
            return False
        amap = {k: (v or "") for k, v in attrs}
        return any(s.matches(tag, amap) for s in self.selectors)

    def handle_starttag(self, tag, attrs):
        if tag in BREAK_TAGS:
            self.parts.append(" ")
        if tag in VOID_TAGS:
            return
        self.stack.append((tag, self._dropped() or self._drops(tag, attrs)))

    def handle_startendtag(self, tag, attrs):
        # `<br/>`, `<img/>`, `<div/>`: nothing to enclose, so nothing to drop.
        if tag in BREAK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in BREAK_TAGS:
            self.parts.append(" ")
        # Close the nearest matching open element, implicitly closing unclosed children.
        # Stray end tags with no open match are ignored.
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not self._dropped():
            self.parts.append(data)


def clean_html(html: str, drop_blocks: Iterable[str] | None = None) -> str:
    """Return the visible text of `html` with boilerplate and adapter blocks removed.

    Drops `script/style/nav/header/footer/aside/noscript` (Req 7.1) and every element
    matching one of `drop_blocks` (Req 7.2), including all their content, then collapses
    whitespace to single spaces. `drop_blocks` holds simple selectors: `tag`, `.class`,
    `#id` or a compound of these such as `div.similar-listings`.
    """
    selectors = [_Selector(s) for s in (drop_blocks or ())]
    parser = _Cleaner(selectors)
    parser.feed(html or "")
    parser.close()
    return _collapse("".join(parser.parts))


def strip_filenames(text: str) -> str:
    """Remove tokens ending in .jpg/.png/.pdf/.webp (Req 7.3), then collapse whitespace."""
    return _collapse(FILENAME_RE.sub(" ", text or ""))


def between_markers(text: str, start: str | None, end: str | None) -> str:
    """Keep the text between the first `start` marker and the next `end` marker (Req 7.4).

    Markers themselves are excluded. A missing or empty `start` (or one not found in the
    text) leaves the beginning untouched; a missing `end` (or none after `start`) keeps
    everything to the end of the text.
    """
    text = text or ""
    lo = 0
    if start:
        i = text.find(start)
        if i != -1:
            lo = i + len(start)
    hi = len(text)
    if end:
        j = text.find(end, lo)
        if j != -1:
            hi = j
    return text[lo:hi].strip()
