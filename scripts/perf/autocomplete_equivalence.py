"""Does autocomplete still find what it found from QLever? (issue #304, contract 2.20c §8.2)

Sends the same inputs to the endpoint as it was at commit ``1e06b36`` (``--old``) and to the new
one (``--new``), both over the same database, the old one with a QLever index built from it.
``--count`` inputs of each kind of ``autocomplete_bench.py`` (one word, several, every word cut
short), for the three class groups, ``limit=20``. Every URI that only one of them gives, and every
``context`` that differs, is put in one of the allowed classes, by computing from the entity's
names (``autocomplete_entities.names``) what each endpoint's rules say about it:

1. ``folding``: accents, apostrophes, punctuation and special letters no longer matter;
2. ``order``: a tie at the last place, or an order that folding changes;
3. ``no_long_word``: several words, none of three letters, find only the start of a name;
4. ``cut``: words after the 64th of a name, short words after its 256th character;
5. ``parent_label``: a parent without an ``entity_labels`` row shows its ``_label``, also where
   another parent has a row (of several, the first in alphabetical order is shown);
6. ``old_index``: the old request failed, or its index lacks the record.

Anything else is ``unexplained``, and the exit code is 1. Local only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import unicodedata
from collections import Counter
from typing import Any, Final

import asyncpg
from autocomplete_bench import WORDS, Client, Typed, draw, read_labels, target_of

from lae.autocomplete.facts import NOT_AT_START, index_rows
from lae.autocomplete.fold import MAX_KEY_CHARS, fold_words, name_key
from lae.search.common import normalize_query, query_words, rank_key

LIMIT: Final = 20
UNEXPLAINED: Final = "unexplained"
CLASSES: Final = ("folding", "order", "no_long_word", "cut", "parent_label", "old_index")


def starts_words(typed: list[str], words: list[str]) -> bool:
    return bool(typed) and all(any(word.startswith(t) for word in words) for t in typed)


def new_rank(names: list[str], words: list[str]) -> int | None:
    """The rank the new endpoint's rules give the entity, read from the rows it searches."""
    name_rows, word_rows = index_rows(names, 1)
    if len(words) == 1:
        ranks = [row.rank for row in word_rows if row.word.startswith(words[0])]
        return min(ranks, default=None)
    key = name_key(words)[:MAX_KEY_CHARS]
    ranks = [row.len for row in name_rows if row.key.startswith(key)]
    if any(len(word) >= 3 for word in words):
        for row in name_rows:
            lexemes = [lexeme.strip("'") for lexeme in row.lexemes.split()]
            long = [word for word in words if len(word) >= 3]
            short = [word for word in words if len(word) < 3]
            if starts_words(long, lexemes) and all(f" {w}" in f" {row.key}" for w in short):
                ranks.append(NOT_AT_START + row.len)
    return min(ranks, default=None)


def uncut_match(names: list[str], words: list[str]) -> bool:
    """Whether a name matches when nothing of it is cut."""
    for name in names:
        every: list[str] = []
        for part in re.findall(r"\S+", name):  # a word longer than the limits is still cut
            every.extend(fold_words(part))
        if starts_words(words, every):
            return True
    return False


def unaccented(words: list[str]) -> list[str]:
    decomposed = (unicodedata.normalize("NFD", word) for word in words)
    return ["".join(c for c in word if not unicodedata.combining(c)) for word in decomposed]


def old_rank(names: list[str], q: str) -> int | None:
    """The rank of the old endpoint: each typed word starts a word of the name as written.

    QLever finds the words with a beginning by their place in a vocabulary sorted without regard
    to accents (``nicolá*`` finds ``Nicola``), so they are compared without them."""
    typed, prefix = unaccented(query_words(q)), q.lower()
    ranks = [
        rank_key(name, prefix)
        for name in names
        if starts_words(typed, unaccented(query_words(name)))
    ]
    return min(ranks, default=None)


def plain(names: list[str]) -> bool:
    """Whether folding changes nothing but case in ``names``."""
    return all(fold_words(name) == query_words(name) for name in names)


class Comparison:
    """The answers to one input, and what the entities in them are called."""

    def __init__(
        self,
        typed: Typed,
        old: tuple[int | None, list[dict[str, Any]]],
        new: tuple[int | None, list[dict[str, Any]]],
        names: dict[str, list[str]],
    ) -> None:
        self.q = normalize_query(typed.q)
        self.words = fold_words(self.q)
        (self.old_status, old_hits), (self.new_status, new_hits) = old, new
        self.old = {hit["id"]: hit for hit in old_hits}
        self.new = {hit["id"]: hit for hit in new_hits}
        self.names = names

    def lost(self, uri: str) -> str:
        """Why ``uri``, which the old endpoint gave, is not in the new answer."""
        if not self.names.get(uri):
            # No entity, or one without a name: missing, whatever was typed. (``folds`` below
            # would call it "folding" for any input with an accent or a comma.)
            return UNEXPLAINED
        names = self.names[uri]
        rank = new_rank(names, self.words)
        if rank is not None:
            worst = (
                max(new_rank(self.names[u], self.words) or 0 for u in self.new) if self.new else -1
            )
            if len(self.new) < LIMIT or rank < worst:
                return UNEXPLAINED
            # Something the old endpoint did not find, or put no higher, took its place.
            before = old_rank(names, self.q)
            others = [old_rank(self.names[u], self.q) for u in self.new.keys() - self.old.keys()]
            ahead = [other is None or before is None or other >= before for other in others]
            return "order" if any(ahead) else UNEXPLAINED
        if uncut_match(names, self.words):
            if len(self.words) > 1 and all(len(word) < 3 for word in self.words):
                return "no_long_word"
            return "cut"
        # The old index split a word, or the typed text, where folding does not.
        return "folding" if self.folds(names) else UNEXPLAINED

    def folds(self, names: list[str]) -> bool:
        return query_words(self.q) != self.words or not plain(names)

    def gained(self, uri: str) -> str:
        """Why ``uri`` is in the new answer only."""
        if self.old_status != 200:
            return "old_index"
        names = self.names[uri]
        rank = old_rank(names, self.q)
        if rank is None:
            return "folding" if self.folds(names) else UNEXPLAINED
        ranks = [r for u in self.old if (r := old_rank(self.names.get(u, []), self.q)) is not None]
        if len(self.old) >= LIMIT and rank >= max(ranks, default=0):
            return "order"
        return "old_index"

    def differences(self, unlabelled: dict[str, set[str]]) -> list[dict[str, Any]]:
        """Every difference; ``unlabelled``: entity → what its document calls those of its
        parents that have no ``entity_labels`` row."""
        if self.new_status != 200:
            return [{"kind": "failed", "class": UNEXPLAINED, "status": self.new_status}]
        found = []
        if self.old_status == 200:
            for uri in self.old.keys() - self.new.keys():
                found.append({"kind": "lost", "class": self.lost(uri), "uri": uri})
        for uri in self.new.keys() - self.old.keys():
            found.append({"kind": "gained", "class": self.gained(uri), "uri": uri})
        for uri in self.new.keys() & self.old.keys():
            before, after = self.old[uri], self.new[uri]
            if before["context"] != after["context"]:
                known = after["context"] in unlabelled.get(uri, set())
                found.append(
                    {
                        "kind": "context",
                        "class": "parent_label" if known else UNEXPLAINED,
                        "uri": uri,
                        "old": before["context"],
                        "new": after["context"],
                    }
                )
            rest = {k: v for k, v in before.items() if k != "context"}
            if rest != {k: v for k, v in after.items() if k != "context"}:
                found.append({"kind": "fields", "class": UNEXPLAINED, "uri": uri})
        for difference in found:
            difference["q"] = self.q
        return found


async def ask(client: Client, typed: Typed) -> tuple[int | None, list[dict[str, Any]]]:
    for _ in range(2):  # a server closes a connection that was idle while the other one worked
        try:
            async with asyncio.timeout(60):
                status, body = await client.get(target_of(typed))
        except (OSError, EOFError, TimeoutError):
            client.close()
            continue
        return status, json.loads(body) if status == 200 else []
    return None, []


async def read_names(
    conn: asyncpg.Connection, uris: set[str]
) -> tuple[dict[str, list[str]], dict[str, set[str]]]:
    """The names of ``uris``, and the labels of their parents without ``entity_labels`` row."""
    rows = await conn.fetch(
        "SELECT uri, names FROM autocomplete_entities WHERE uri = ANY($1::text[])", list(uris)
    )
    found = await conn.fetch(
        "SELECT a.uri, p.value FROM autocomplete_entities a, jsonb_each_text(a.parents) p "
        "WHERE a.uri = ANY($1::text[]) AND p.value IS NOT NULL "
        "AND NOT EXISTS (SELECT FROM entity_labels e WHERE e.uri = p.key)",
        list(uris),
    )
    unlabelled: dict[str, set[str]] = {}
    for uri, label in found:
        unlabelled.setdefault(uri, set()).add(label)
    return {row["uri"]: row["names"] for row in rows}, unlabelled


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    labels, _ = await read_labels(dsn)
    old, new = Client(args.old, {}), Client(args.new, {})
    conn = await asyncpg.connect(dsn)
    counts: dict[str, Counter[str]] = {}
    details: list[dict[str, Any]] = []
    kinds: dict[str, Any] = {}
    for words in WORDS:
        inputs = draw(labels, words, args.count, random.Random(f"{args.seed}-{words}"))
        same = failed = answers = 0
        tally: Counter[str] = Counter()
        touched: Counter[str] = Counter()
        for typed in inputs:
            before, after = await ask(old, typed), await ask(new, typed)
            uris = {hit["id"] for hit in (*before[1], *after[1])}
            names, unlabelled = await read_names(conn, uris)
            found = Comparison(typed, before, after, names).differences(unlabelled)
            same += not found
            failed += before[0] != 200
            answers += len(after[1])
            tally.update(f"{d['kind']}:{d['class']}" for d in found)
            touched.update({d["class"] for d in found})
            for difference in found:
                shown = [
                    unicodedata.normalize("NFC", n) for n in names.get(difference.get("uri"), [])
                ]
                details.append(
                    {"words": words, "types": typed.classes, **difference, "names": shown}
                )
        kinds[words] = {
            "inputs": len(inputs),
            "same_answer": same,
            "old_failed": failed,
            "results_new": answers,
            "differences": dict(sorted(tally.items())),
            "inputs_by_class": dict(sorted(touched.items())),
        }
        counts[words] = Counter(d["class"] for d in details if d["words"] == words)
    await conn.close()
    total: Counter[str] = sum(counts.values(), Counter())
    summary = {
        "inputs": sum(kind["inputs"] for kind in kinds.values()),
        "by_kind": kinds,
        "differences_by_class": {name: total[name] for name in (*CLASSES, UNEXPLAINED)},
        "pass": total[UNEXPLAINED] == 0,
    }
    return summary, details


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--old", required=True, help="base URL of the api at commit 1e06b36")
    parser.add_argument("--new", required=True, help="base URL of the api of this checkout")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--count", type=int, default=200, help="inputs of each kind")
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
