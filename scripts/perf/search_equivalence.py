"""Does faceted search still find what it found? (issue #305, contract 2.20d §8.1)

Sends the same searches to ``GET /api/search`` as it was at commit ``6ec4078`` (``--old``) and to
``GET /api/search`` and ``GET /api/search/facets`` of this checkout (``--new``), both over the
same database and each with an index of its own, freshly built from the same export
(``--export``). It compares the **total**, the **set of URIs of the first 500 results** and
**every facet count**, and puts each difference in one class.

**How a difference is explained.** The script reads every record's own triples from the export
and works out by itself, in Python, which records each search matches by the old rules (every
word in one text of the record, as written) and by the new ones (every folded word anywhere in
the record's names). It then checks that *both* endpoints answered exactly what their rules say:
total, URIs and counts. So a difference between the endpoints is a difference between the two
sets of records, and each record in only one of them is looked at for the reason:

1. ``across_names``: the words stand in different names of the record (B47);
2. ``folding``: accents, apostrophes, special letters and marks;
3. ``turkish_or_digits``: a word with ``İ``, or one glued to a raised or lowered digit;
4. ``order``: both have the record, but not among the first 500 (another order);
5. ``inactive``: no active row in PostgreSQL;
6. ``script``: an unfinished word in another script, where QLever's order of words is not that of
   their characters;
7. ``year_edge``: a date with a time zone at the edge of a year;
8. ``old_failed``: the old request failed or timed out (its index is as new as the other here).

A total or a count that differs gets the class most of its records have. Anything else, and any
answer that is not what the endpoint's own rules say, is ``unexplained``: exit code 1.
**A record that the new rules match and the new endpoint does not give is always unexplained**,
but for the eight scripts of class 6.

    uv run --project backend python scripts/perf/search_equivalence.py \\
        --old http://127.0.0.1:9405 --new http://127.0.0.1:9305 --export sample.nq.gz

``--count`` scales the 600 searches (``KINDS``). Local only: never in CI.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import random
import re
import sys
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlencode

from autocomplete_bench import Client

from lae.autocomplete.fold import fold_text, fold_words
from lae.rdf.search_form import (
    BEGIN_PATHS,
    END_PATHS,
    REFERENCE_FACETS,
    REPRESENTATION,
)
from lae.search.common import class_iris, query_words

KINDS: Final = {
    "one word": 150,
    "two or three words": 150,
    "filters": 150,
    "several values": 50,
    "dates": 50,
    "class only": 50,
}
FIRST: Final = 500
PAGE_SIZE: Final = 20
FACET_LIMIT: Final = 50
MAX_WORDS: Final = 8
MIN_PREFIX: Final = 2
UNEXPLAINED: Final = "unexplained"
CLASSES: Final = (
    "across_names",
    "folding",
    "turkish_or_digits",
    "order",
    "inactive",
    "script",
    "year_edge",
    "old_failed",
)
HALF_VOWELS: Final = ("KANNADA", "SINHALA", "TAMIL", "THAI", "LAO", "BENGALI", "MALAYALAM", "ORIYA")
CRM: Final = "http://www.cidoc-crm.org/cidoc-crm/"
RDF_TYPE: Final = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL: Final = "http://www.w3.org/2000/01/rdf-schema#label"
FACETS: Final = ("class", *REFERENCE_FACETS, "has_iiif")
_LINE: Final = re.compile(r'<([^>]*)> <([^>]*)> (<[^>]*>|"(?:[^"\\]|\\.)*"\S*) (?:<([^>]*)> )?\.$')
_ESCAPE: Final = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|(.))")
_LITERAL: Final = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NODE: Final = "/node/"

Ids = set[int]


# --- the records --------------------------------------------------------------------------------


@dataclass
class Record:
    """One record, read from its own triples."""

    uri: str
    classes: list[str]
    labels: list[str]
    names: list[str]
    values: dict[str, set[str]]
    begins: list[str]
    ends: list[str]

    @property
    def texts(self) -> list[str]:
        return [*self.labels, *self.names]

    @property
    def length(self) -> int:
        return min(map(len, self.labels or self.names), default=0)

    @property
    def begin(self) -> int | None:
        return min((year(text) for text in self.begins), default=None)

    @property
    def end(self) -> int | None:
        return max((year(text) for text in self.ends), default=None)


def year(text: str) -> int:
    found = re.match(r"-?\d{4,}", text)
    assert found is not None, text
    return int(found[0])


def unescape(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        if code := match[1] or match[2]:
            return chr(int(code, 16))
        return {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}.get(match[3], match[3])

    return _ESCAPE.sub(one, text) if "\\" in text else text


def full(path: str) -> tuple[str, ...]:
    return tuple(CRM + step.removeprefix("crm:") for step in path.split("/"))


def read_records(export: str) -> list[Record]:
    """Every record of the export, from the lines of the default graph."""
    paths = {
        **{name: [full(p) for p in found] for name, found in REFERENCE_FACETS.items()},
        "begins": [full(p) for p in BEGIN_PATHS],
        "ends": [full(p) for p in END_PATHS],
        "names": [full("crm:P1_is_identified_by/crm:P190_has_symbolic_content")],
        "images": [full(REPRESENTATION)],
    }
    wanted = {step for found in paths.values() for path in found for step in path}
    edges: dict[str, dict[tuple[str, str], list[str]]] = defaultdict(lambda: defaultdict(list))
    with gzip.open(export, "rt", encoding="utf-8") as lines:
        for line in lines:
            match = _LINE.match(line.rstrip("\n"))
            assert match is not None, line[:300]
            subject, predicate, end, graph = match.groups()
            if graph is None and (predicate in wanted or predicate in (RDF_TYPE, RDFS_LABEL)):
                edges[subject.split(_NODE)[0]][subject, predicate].append(end)

    def literals(ends: Iterable[str]) -> list[str]:
        return [unescape(_LITERAL.match(end)[1]) for end in ends if end[0] == '"']  # type: ignore[index]

    records = []
    for uri, own in edges.items():

        def ends(name: str, own: Any = own, uri: str = uri) -> list[str]:
            found = []
            for path in paths[name]:
                at = [f"<{uri}>"]
                for step in path:
                    at = [e for node in at for e in own.get((node[1:-1], step), ())]
                found += at
            return found

        classes = [end[1:-1] for end in own.get((uri, RDF_TYPE), ())]
        if not classes:
            continue
        values = {name: {e[1:-1] for e in ends(name) if e[0] == "<"} for name in REFERENCE_FACETS}
        values["class"] = set(classes)
        values["has_iiif"] = {"true"} if ends("images") else set()
        records.append(
            Record(
                uri,
                classes,
                literals(own.get((uri, RDFS_LABEL), ())),
                literals(ends("names")),
                values,
                literals(ends("begins")),
                literals(ends("ends")),
            )
        )
    records.sort(key=lambda record: record.uri)
    return records


# --- the two sets of rules -----------------------------------------------------------------------


_SAME_PLACE: Final = str.maketrans(
    {
        "ø": "o", "ł": "l", "đ": "d", "ħ": "h", "æ": "ae", "œ": "oe", "ß": "ss",
        "ך": "כ", "ם": "מ", "ן": "נ", "ף": "פ", "ץ": "צ",
    }
)  # fmt: skip
"""Letters that sort like others in QLever's vocabulary (ICU, first level)."""
_LETTER_MARKS: Final = "\u0653\u0654\u0655"
"""Madda and hamza: an alef with one of them sorts as a letter of its own."""


def unaccented(word: str) -> str:
    """QLever finds the words with a beginning by their place in a vocabulary sorted without
    regard to accents (``nicolá*`` finds ``Nicola``, ``cal*`` finds ``całość`` and
    ``no*`` finds ``Nº``)."""
    plain = "".join(
        char
        for char in unicodedata.normalize("NFKD", word)
        if not unicodedata.combining(char) or char in _LETTER_MARKS
    )
    return unicodedata.normalize("NFC", plain).translate(_SAME_PLACE)


def indexed_words(text: str) -> list[str]:
    """The words QLever's text index made of a text: runs of letters and decimal digits, split
    before they are lowered (``query_words``, for what is typed, lowers first and keeps raised and
    lowered digits: ``C₂₄H₂₇Cl₅`` is one word there and three here)."""
    if text.isascii():
        return query_words(text)
    kept = (c if (k := unicodedata.category(c))[0] == "L" or k == "Nd" else " " for c in text)
    return [word.lower() for word in "".join(kept).split()]


class Vocabulary:
    """Words, and where each stands; the places of the words with a beginning."""

    def __init__(self) -> None:
        self.places: dict[str, Ids] = defaultdict(set)
        self.words: list[str] = []

    def close(self) -> None:
        self.words = sorted(self.places)

    def starting(self, prefix: str) -> Ids:
        found: Ids = set()
        for word in self.words[bisect_left(self.words, prefix) :]:
            if not word.startswith(prefix):
                break
            found |= self.places[word]
        return found


@dataclass(frozen=True)
class Search:
    kind: str
    q: str = ""
    filters: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """Facet → values, any of them (class IRIs for ``class``)."""
    date_from: int | None = None
    date_to: int | None = None

    def params(self, class_names: dict[str, str]) -> list[tuple[str, str]]:
        found = [("q", self.q)] if self.q else []
        for name, values in self.filters:
            for value in values:
                shown = class_names[value] if name == "class" else value
                found.append(("class" if name == "class" else f"facet.{name}", shown))
        if self.date_from is not None:
            found.append(("facet.date_from", str(self.date_from)))
        if self.date_to is not None:
            found.append(("facet.date_to", str(self.date_to)))
        return found


class Rules:
    """Which records a search matches, by the old rules and by the new ones."""

    def __init__(self, records: list[Record]) -> None:
        self.records = records
        self.all = set(range(len(records)))
        self.owner: list[int] = []  # the record of each text
        self.old_whole, self.old_start, self.folded = Vocabulary(), Vocabulary(), Vocabulary()
        self.having: dict[str, dict[str, Ids]] = {name: defaultdict(set) for name in FACETS}
        for number, record in enumerate(records):
            for text in record.texts:
                place = len(self.owner)
                self.owner.append(number)
                for word in set(indexed_words(text)):
                    self.old_whole.places[word].add(place)
                    self.old_start.places[unaccented(word)].add(place)
                for word in fold_text(text):  # of a record every word, however long the text
                    self.folded.places[word].add(number)
            for name in FACETS:
                for value in record.values[name]:
                    self.having[name][value].add(number)
        self._last: tuple[str | None, list[Ids]] = (None, [])
        for vocabulary in (self.old_whole, self.old_start, self.folded):
            vocabulary.close()

    def old_words(self, q: str) -> list[Ids]:
        """For each word of ``q``, the texts that have it."""
        words = list(dict.fromkeys(query_words(q)))[:MAX_WORDS]
        return [
            self.old_start.starting(unaccented(word))
            if number == len(words) and len(word) >= MIN_PREFIX
            else self.old_whole.places.get(word, set())
            for number, word in enumerate(words, 1)
        ]

    def old_records(self, q: str) -> list[Ids]:
        """For each word of ``q``, the records that have it; kept for the search last asked for."""
        if self._last[0] != q:
            self._last = (q, [{self.owner[p] for p in places} for places in self.old_words(q)])
        return self._last[1]

    def old_text(self, q: str) -> Ids:
        return {self.owner[place] for place in set.intersection(*self.old_words(q))}

    def new_text(self, q: str) -> Ids:
        words = list(dict.fromkeys(fold_words(q)))[:MAX_WORDS]
        found = [
            self.folded.starting(word)
            if number == len(words) and len(word) >= MIN_PREFIX
            else self.folded.places.get(word, set())
            for number, word in enumerate(words, 1)
        ]
        return set.intersection(*found)

    def filtered(self, search: Search, without: str | None = None) -> Ids:
        found = self.all
        for name, values in search.filters:
            if name != without:
                found = found & set().union(*(self.having[name].get(v, set()) for v in values))
        if search.date_to is not None:
            last = search.date_to
            found = {n for n in found if (b := self.records[n].begin) is not None and b <= last}
        if search.date_from is not None:
            first = search.date_from
            found = {n for n in found if (e := self.records[n].end) is not None and e >= first}
        return found

    def counts(self, name: str, matching: Ids) -> dict[str, int]:
        counted: Counter[str] = Counter()
        for number in matching:
            counted.update(self.records[number].values[name])
        return dict(counted)

    # -- the reasons ---------------------------------------------------------------------------

    def folding(self, record: Record, words: Iterable[str]) -> str:
        """Which folding makes one of ``words`` stand in the record, or not stand there."""
        special = plain = False
        for word in words:
            for text in record.texts:
                for chunk in text.split():
                    parts = fold_words(chunk)
                    before = indexed_words(chunk)
                    starts = map(unaccented, before)
                    if parts == before or not any(
                        part.startswith(word) for part in (*parts, *before, *starts)
                    ):
                        continue
                    if "İ" in chunk or any(
                        unicodedata.category(c) == "No" or unicodedata.normalize("NFKC", c) != c
                        for c in chunk
                        if unicodedata.normalize("NFKC", c).isdigit()
                    ):
                        special = True
                    else:
                        plain = True
        return "turkish_or_digits" if special else "folding" if plain else UNEXPLAINED

    def gained(self, q: str, number: int) -> str:
        """Why only the new rules match the text of the record."""
        lacking = [
            word
            for word, records in zip(
                dict.fromkeys(query_words(q)), self.old_records(q), strict=False
            )
            if number not in records
        ]
        if not lacking and query_words(q):
            return "across_names"
        folded = [word for text in lacking for word in fold_words(text)] or fold_words(q)
        reason = self.folding(self.records[number], folded)
        if reason == UNEXPLAINED and fold_words(q) != query_words(q):
            return "turkish_or_digits" if "İ" in q else "folding"
        return reason

    def lost(self, q: str, number: int) -> str:
        """Why only the old rules match the text of the record."""
        reason = self.folding(self.records[number], [unaccented(w) for w in query_words(q)])
        if reason == UNEXPLAINED and fold_words(q) != query_words(q):
            return "turkish_or_digits" if "İ" in q else "folding"
        return reason


# --- what is searched for ------------------------------------------------------------------------


_WORD: Final = re.compile(r"[^\W_]+")


class Drawer:
    """Draws distinct searches from the records, so that most of them find something."""

    def __init__(self, records: list[Record], seed: int) -> None:
        self.rng = random.Random(seed)
        self.records = records
        self.foreign = [r for r in records if any(not text.isascii() for text in r.texts)]
        self.dated = [r for r in records if r.begins and r.ends]
        self.early = [r for r in self.dated if (r.begin or 0) < 0]
        frequent: dict[str, Counter[str]] = {name: Counter() for name in FACETS}
        for record in records:
            for name in FACETS:
                frequent[name].update(record.values[name])
        self.frequent = {name: [v for v, _ in c.most_common(50)] for name, c in frequent.items()}

    def record(self) -> Record:
        return self.rng.choice(self.foreign if self.rng.random() < 0.35 else self.records)

    def word(self, text: str) -> str | None:
        """A word as someone types it: often unfinished; sometimes with its punctuation."""
        whole = self.rng.random() < 0.2
        words = [w for w in text.split() if _WORD.search(w)] if whole else _WORD.findall(text)
        if not words:
            return None
        word = self.rng.choice(words)
        if self.rng.random() < 0.6 and len(word) > 2:
            word = word[: self.rng.randint(2, len(word))]
        return word

    def one_word(self) -> Search | None:
        record = self.record()
        if not record.texts or (word := self.word(self.rng.choice(record.texts))) is None:
            return None
        return Search("one word", word)

    def words(self) -> Search | None:
        record, size = self.record(), self.rng.randint(2, 3)
        if not record.texts:
            return None
        if self.rng.random() < 0.5 and len(record.texts) > 1:  # from several of its names
            pool = [w for text in record.texts for w in _WORD.findall(text)]
        else:
            pool = _WORD.findall(self.rng.choice(record.texts))
        if len(pool) < size:
            return None
        chosen = self.rng.sample(pool, size)
        if self.rng.random() < 0.6:
            chosen[-1] = chosen[-1][: self.rng.randint(1, len(chosen[-1]))]
        return Search("two or three words", " ".join(chosen))

    def filters(self, turn: int) -> Search | None:
        kinds = (*FACETS, "date_from", "date_to", "both dates", "several")
        kind = kinds[turn % len(kinds)]
        record = self.rng.choice(self.dated if "date" in kind else self.records)
        q = ""
        if self.rng.random() < 0.5 and record.texts:
            q = self.word(self.rng.choice(record.texts)) or ""
        dates: dict[str, int | None] = {}
        if kind in ("date_from", "both dates"):
            dates["date_from"] = (record.begin or 0) - self.rng.choice((0, 0, 10))
        if kind in ("date_to", "both dates"):
            dates["date_to"] = (record.end or 0) + self.rng.choice((0, 0, 10))
        chosen = [kind] if kind in FACETS else []
        if kind == "several":
            chosen = self.rng.sample([n for n in FACETS if record.values[n]] or ["class"], 1)
            chosen += [n for n in FACETS if record.values[n] and n not in chosen][:2]
        filters = []
        for name in chosen:
            if not record.values[name]:
                return None
            filters.append((name, (self.rng.choice(sorted(record.values[name])),)))
        return Search("filters", q, tuple(filters), **dates)

    def several(self) -> Search | None:
        name = self.rng.choice(("class", *REFERENCE_FACETS))
        pool = self.frequent[name]
        if len(pool) < 2:
            return None
        values = tuple(self.rng.sample(pool, self.rng.randint(2, min(5, len(pool)))))
        q = ""
        if self.rng.random() < 0.4 and (record := self.record()).texts:
            q = (self.word(self.rng.choice(record.texts)) or "")[:3]
        return Search("several values", q, ((name, values),))

    def dates(self, turn: int) -> Search | None:
        early = turn % 3 == 0 and self.early
        record = self.rng.choice(self.early if early else self.dated)
        first, last = record.begin or 0, record.end or 0
        shape = turn % 4
        return Search(
            "dates",
            date_from=None if shape == 0 else first + self.rng.randint(-50, 50),
            date_to=None if shape == 1 else last + self.rng.randint(-50, 50),
        )

    def class_only(self, turn: int) -> Search | None:
        pool = self.frequent["class"]
        size = 1 if turn < len(pool) else self.rng.randint(2, 3)
        chosen = (pool[turn],) if size == 1 else tuple(self.rng.sample(pool, size))
        return Search("class only", "", (("class", chosen),))

    def draw(self, scale: float) -> list[Search]:
        found: dict[Search, None] = {}
        for kind, count in KINDS.items():
            wanted, turn = max(1, round(count * scale)), 0
            while wanted and turn < 100_000:
                search = {
                    "one word": self.one_word,
                    "two or three words": self.words,
                    "filters": lambda turn=turn: self.filters(turn),
                    "several values": self.several,
                    "dates": lambda turn=turn: self.dates(turn),
                    "class only": lambda turn=turn: self.class_only(turn),
                }[kind]()
                turn += 1
                if search is not None and search not in found and len(search.q) <= 200:
                    found[search] = None
                    wanted -= 1
            if wanted:
                raise SystemExit(f"not enough distinct searches: {kind}")
        return list(found)


# --- asking -------------------------------------------------------------------------------------


@dataclass
class Answer:
    """One endpoint's answer: the first 500 results and the counts."""

    status: int | None = None
    code: str | None = None
    total: int = 0
    uris: list[str] = field(default_factory=list)
    facets: dict[str, dict[str, int]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)


async def get(client: Client, target: str) -> tuple[int | None, Any]:
    for _ in range(2):  # a server closes a connection that was idle while the other one worked
        try:
            async with asyncio.timeout(60):
                status, body = await client.get(target)
        except (OSError, EOFError, TimeoutError):
            client.close()
            continue
        return status, json.loads(body)
    return None, {}


def counts_of(body: dict[str, Any], class_iri: dict[str, str]) -> dict[str, dict[str, int]]:
    return {
        facet["name"]: {
            class_iri[v["value"]] if facet["name"] == "class" else v["value"]: v["count"]
            for v in facet["values"]
        }
        for facet in body["facets"]
        if not facet["page_only"]
    }


async def ask(
    client: Client, params: list[tuple[str, str]], class_iri: dict[str, str], *, new: bool
) -> Answer:
    answer = Answer()
    page = 1
    while page == 1 or (page <= FIRST // PAGE_SIZE and (page - 1) * PAGE_SIZE < answer.total):
        asked = urlencode([*params, ("page", str(page))])
        answer.status, body = await get(client, f"/api/search?{asked}")
        if answer.status != 200:
            answer.code = body.get("code")
            return answer
        if page == 1:
            answer.total = body["total"]
            if not new:
                answer.facets = counts_of(body, class_iri)
        answer.uris += [hit["uri"] for hit in body["results"]]
        page += 1
    if new:
        status, body = await get(client, f"/api/search/facets?{urlencode(params)}")
        if status != 200:
            answer.status, answer.code = status, body.get("code")
            return answer
        answer.facets, answer.missing = counts_of(body, class_iri), body["missing"]
    return answer


# --- comparing ----------------------------------------------------------------------------------


def scripts(q: str) -> set[str]:
    """The scripts of the last word of ``q``, the one that may be unfinished."""
    words = fold_words(q)
    return {unicodedata.name(c, "?").split()[0] for c in words[-1]} if words else set()


def listed(counts: dict[str, int]) -> dict[str, int]:
    """The counts an endpoint lists: the 50 most frequent, ties by the value."""
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return dict(ordered[:FACET_LIMIT])


class Comparison:
    """The two answers to one search, held against the rules of each."""

    def __init__(self, rules: Rules, search: Search, old: Answer, new: Answer) -> None:
        self.rules, self.search, self.old, self.new = rules, search, old, new
        self.numbers = {record.uri: n for n, record in enumerate(rules.records)}
        self.found: list[dict[str, Any]] = []
        q = search.q
        self.old_text = rules.old_text(q) if query_words(q) else (set() if q else rules.all)
        self.new_text = rules.new_text(q) if fold_words(q) else (set() if q else rules.all)
        self.reasons: dict[int, str] = {}

    def add(self, kind: str, klass: str, **details: Any) -> None:
        self.found.append({"kind": kind, "class": klass, **details})

    def reason(self, number: int) -> str:
        """Why one of the two texts matches the record and the other does not."""
        if number not in self.reasons:
            why = self.rules.gained if number in self.new_text else self.rules.lost
            self.reasons[number] = why(self.search.q, number)
        return self.reasons[number]

    def most(self, numbers: Ids) -> str:
        """The class of a figure that differs by the records ``numbers``."""
        reasons = Counter(self.reason(number) for number in numbers)
        if not reasons or UNEXPLAINED in reasons:
            return UNEXPLAINED
        return reasons.most_common(1)[0][0]

    def run(self) -> list[dict[str, Any]]:
        if self.new.status != 200:
            self.add("new failed", UNEXPLAINED, code=self.new.code)
            return self.found
        if self.new.missing:
            self.add("counts missing", UNEXPLAINED, facets=self.new.missing)
        filtered = self.rules.filtered(self.search)
        wanted_new, wanted_old = self.new_text & filtered, self.old_text & filtered
        self.obeys_new(wanted_new)
        if self.old.status != 200:
            self.add("old failed", "old_failed", code=self.old.code)
            return self.found
        self.obeys_old(wanted_old)

        if self.old.total != self.new.total:
            self.add(
                "total",
                self.most(wanted_new ^ wanted_old),
                old=self.old.total,
                new=self.new.total,
            )
        old_uris, new_uris = set(self.old.uris), set(self.new.uris)
        for uri in sorted(old_uris ^ new_uris):
            number = self.numbers.get(uri)
            kind = "gained" if uri in new_uris else "lost"
            if number is None:
                klass = UNEXPLAINED
            elif number in wanted_new and number in wanted_old:
                elsewhere = self.new if uri in old_uris else self.old
                klass = "order" if elsewhere.total > FIRST else UNEXPLAINED
            else:
                klass = self.reason(number)
            self.add(kind, klass, uri=uri)
        for name in FACETS:
            self.counts(name)
        return self.found

    def obeys_new(self, wanted: Ids) -> None:
        """The new endpoint gives what its rules say, in their order."""
        records = self.rules.records
        q = self.search.q
        key = (lambda n: (records[n].length, records[n].uri)) if q else (lambda n: records[n].uri)
        expected = [records[n].uri for n in sorted(wanted, key=key)]
        extra = set(self.new.uris) - set(expected)
        lacking = set(expected[:FIRST]) - set(self.new.uris)
        odd = scripts(q) - {"LATIN", "DIGIT"}
        if self.new.total != len(expected) or extra or (lacking and not extra):
            more = self.new.total > len(expected)
            allowed = odd if more else {s for s in odd if s in HALF_VOWELS}
            self.add(
                "new rules",
                "script" if allowed else UNEXPLAINED,
                expected=len(expected),
                new=self.new.total,
                extra=sorted(extra)[:5],
                lacking=sorted(lacking)[:5],
            )
        elif self.new.uris != expected[:FIRST]:
            self.add("new order", UNEXPLAINED)

    def obeys_old(self, wanted: Ids) -> None:
        """The old endpoint gives what this script takes for its rules: a check of the script."""
        expected = {self.rules.records[n].uri for n in wanted}
        uris = set(self.old.uris)
        if self.old.total != len(expected) or uris - expected:
            self.add(
                "old rules",
                UNEXPLAINED,
                expected=len(expected),
                old=self.old.total,
                extra=sorted(uris - expected)[:5],
                lacking=sorted(expected - uris)[:5] if self.old.total <= FIRST else [],
            )

    def counts(self, name: str) -> None:
        filtered = self.rules.filtered(self.search, without=name)
        by_new, by_old = self.new_text & filtered, self.old_text & filtered
        for which, answer, matching in (("new", self.new, by_new), ("old", self.old, by_old)):
            if answer.facets.get(name, {}) != listed(self.rules.counts(name, matching)):
                odd = which == "new" and scripts(self.search.q) - {"LATIN", "DIGIT"}
                self.add(f"{which} counts", "script" if odd else UNEXPLAINED, facet=name)
        before, after = self.old.facets.get(name, {}), self.new.facets.get(name, {})
        for value in sorted(before.keys() | after.keys()):
            if before.get(value) != after.get(value):
                having = self.rules.having[name].get(value, set())
                differing = (by_new ^ by_old) & having
                # A value pushed over the limit of 50 by others that differ.
                klass = self.most(differing or by_new ^ by_old)
                self.add(
                    "count",
                    klass,
                    facet=name,
                    value=value,
                    old=before.get(value),
                    new=after.get(value),
                )


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    records = read_records(args.export)
    rules = Rules(records)
    class_iri = class_iris(1)
    class_names = {iri: name for name, iri in class_iri.items()}
    searches = Drawer(records, args.seed).draw(args.count / sum(KINDS.values()))
    print(f"{len(records)} records, {len(searches)} searches", file=sys.stderr)
    position = iter(enumerate(searches))
    results: dict[int, list[dict[str, Any]]] = {}
    answered: dict[int, tuple[int, int, int | None]] = {}

    async def worker() -> None:
        old, new = Client(args.old, {}), Client(args.new, {})
        for number, search in position:
            params = search.params(class_names)
            before = await ask(old, params, class_iri, new=False)
            after = await ask(new, params, class_iri, new=True)
            results[number] = Comparison(rules, search, before, after).run()
            answered[number] = (before.total, after.total, before.status)
            if len(results) % 50 == 0:
                print(f"{len(results)} done", file=sys.stderr)

    await asyncio.gather(*(worker() for _ in range(args.workers)))
    details = []
    kinds: dict[str, dict[str, Any]] = {
        kind: {"searches": 0, "same": 0, "found_something": 0} for kind in KINDS
    }
    by_class: dict[str, Counter[str]] = {name: Counter() for name in (*CLASSES, UNEXPLAINED)}
    touched: Counter[str] = Counter()
    for number, search in enumerate(searches):
        found = results[number]
        kinds[search.kind]["searches"] += 1
        kinds[search.kind]["same"] += not found
        kinds[search.kind]["found_something"] += answered[number][1] > 0
        for difference in found:
            by_class[difference["class"]][difference["kind"]] += 1
        touched.update({d["class"] for d in found})
        if found:
            details.append({"search": search.params(class_names), "differences": found})
    summary = {
        "records": len(records),
        "searches": len(searches),
        "seed": args.seed,
        "by_kind": kinds,
        "same_answer": sum(kind["same"] for kind in kinds.values()),
        "old_failed": sum(status != 200 for _, _, status in answered.values()),
        "results_old": sum(old for old, _, _ in answered.values()),
        "results_new": sum(new for _, new, _ in answered.values()),
        "differences_by_class": {
            name: {"searches": touched[name], **dict(sorted(counted.items()))}
            for name, counted in by_class.items()
        },
        "pass": not by_class[UNEXPLAINED],
    }
    return summary, details


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--old", required=True, help="base URL of the api at commit 6ec4078")
    parser.add_argument("--new", required=True, help="base URL of the api of this checkout")
    parser.add_argument("--export", required=True, help="the export both indexes were built from")
    parser.add_argument("--count", type=int, default=600, help="searches in all")
    parser.add_argument("--workers", type=int, default=4, help="searches at the same time")
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--out", help="write every difference here")
    args = parser.parse_args(argv)
    summary, details = asyncio.run(run(args))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(details, handle, ensure_ascii=False, indent=1)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
