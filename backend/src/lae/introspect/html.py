"""Reading a web page's title, OpenGraph tags and embedded JSON-LD, safely (Step 2.12).

The page is untrusted. It is tokenized with the standard library's ``html.parser`` (a tokenizer:
nothing is executed, loaded or resolved), on at most ``MAX_HTML_CHARS`` characters, and the
parser stops after ``MAX_TAGS`` tags. Embedded JSON-LD (``<script type="application/ld+json">``)
is parsed as plain JSON, at most ``MAX_JSONLD_BLOCKS`` blocks of ``MAX_JSONLD_CHARS`` each; it is
data only: its ``@context`` is never fetched and nothing is expanded. Every string kept is
whitespace-normalized and cut to ``MAX_TEXT``.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final

import orjson

MAX_HTML_CHARS: Final = 1_000_000
MAX_TAGS: Final = 20_000
MAX_JSONLD_BLOCKS: Final = 8
MAX_JSONLD_CHARS: Final = 256_000
MAX_TEXT: Final = 1000

_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_\-:.]+)""", re.I)
_SPACE = re.compile(r"\s+")

OPEN_GRAPH: Final = (
    "og:title",
    "og:description",
    "og:image",
    "og:site_name",
    "og:type",
    "og:url",
    "twitter:title",
    "description",
)


@dataclass
class PageMetadata:
    """What a page says about itself."""

    title: str | None = None
    language: str | None = None
    canonical: str | None = None
    meta: dict[str, str] = field(default_factory=dict)
    """``og:*``, ``twitter:title`` and ``description``, the first of each."""
    jsonld: list[Any] = field(default_factory=list)
    """The embedded JSON-LD blocks that parsed, as plain JSON."""

    @property
    def best_title(self) -> str | None:
        """``og:title``, else ``<title>``, else ``twitter:title``, else a JSON-LD name."""
        for candidate in (self.meta.get("og:title"), self.title, self.meta.get("twitter:title")):
            if candidate:
                return candidate
        for block in self.jsonld:
            for item in block if isinstance(block, list) else [block]:
                if isinstance(item, dict):
                    for key in ("name", "headline"):
                        value = item.get(key)
                        if isinstance(value, str) and value.strip():
                            return clean(value)
        return None


def clean(text: str) -> str:
    """Collapse whitespace and cut to ``MAX_TEXT`` characters."""
    return _SPACE.sub(" ", text).strip()[:MAX_TEXT]


class _Stop(Exception):
    """Raised inside the parser when it has seen enough tags."""


class _Scraper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = PageMetadata()
        self.tags = 0
        self._title: list[str] | None = None
        self._script: list[str] | None = None
        self._script_chars = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags += 1
        if self.tags > MAX_TAGS:
            raise _Stop
        values = {name.lower(): (value or "") for name, value in attrs}
        if tag == "html" and values.get("lang") and self.found.language is None:
            self.found.language = clean(values["lang"])[:35]
        elif tag == "title" and self.found.title is None and self._title is None:
            self._title = []
        elif tag == "meta":
            key = (values.get("property") or values.get("name") or "").strip().lower()
            content = values.get("content", "")
            if key in OPEN_GRAPH and content.strip() and key not in self.found.meta:
                self.found.meta[key] = clean(content)
        elif tag == "link" and "canonical" in values.get("rel", "").lower().split():
            if self.found.canonical is None and values.get("href"):
                self.found.canonical = clean(values["href"])
        elif tag == "script":
            kind = values.get("type", "").split(";")[0].strip().lower()
            if kind == "application/ld+json" and len(self.found.jsonld) < MAX_JSONLD_BLOCKS:
                self._script = []
                self._script_chars = 0

    def handle_data(self, data: str) -> None:
        if self._title is not None:
            self._title.append(data)
        if self._script is not None:
            self._script_chars += len(data)
            if self._script_chars > MAX_JSONLD_CHARS:
                self._script = None  # too big: skipped
            else:
                self._script.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._title is not None:
            text = clean("".join(self._title))
            self.found.title = text or None
            self._title = None
        elif tag == "script" and self._script is not None:
            try:
                self.found.jsonld.append(orjson.loads("".join(self._script)))
            except orjson.JSONDecodeError:
                pass
            self._script = None


def charset(content_type_header: str, body: bytes) -> str:
    """The page's encoding: the ``charset`` parameter, a ``<meta charset>``, else UTF-8."""
    for part in content_type_header.split(";")[1:]:
        name, _, value = part.partition("=")
        if name.strip().lower() == "charset":
            candidate = value.strip().strip("\"'")
            if _known(candidate):
                return candidate
    match = _META_CHARSET.search(body[:2048])
    if match is not None:
        candidate = match.group(1).decode("ascii", "replace")
        if _known(candidate):
            return candidate
    return "utf-8"


def _known(name: str) -> bool:
    try:
        codecs.lookup(name)
    except LookupError:
        return False
    return True


def scrape(body: bytes, content_type_header: str = "") -> PageMetadata:
    """Title, language, canonical link, OpenGraph tags and JSON-LD of an HTML page (bounded)."""
    text = body.decode(charset(content_type_header, body), errors="replace")[:MAX_HTML_CHARS]
    scraper = _Scraper()
    try:
        scraper.feed(text)
        scraper.close()
    except _Stop:
        pass
    return scraper.found
