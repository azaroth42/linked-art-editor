"""Fills the spike's name tables in its own database (``lae_i320``), never in a real one.

``ent`` holds the ``entity_labels`` columns of the source database plus an integer key ``eid``.
``names.tsv`` is a QLever answer: ``<entity>\\t"content"`` for every ``Name`` of every entity. The
two give the names of each entity: its labels, its default label and its alternate names, folded
(lower case, NFKD without combining marks) and distinct.

- ``names(eid, type, folded, len)``: one row per name;
- ``name_words(eid, type, word, rank)``: one row per distinct word of a name; ``rank`` is the
  length of the name, plus 1,000,000 unless the word is its first (the ranking of
  ``lae.search.autocomplete.rank_key``).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
import unicodedata
from collections.abc import Iterator
from typing import Final

NOT_AT_START: Final = 1_000_000
MAX_NAME: Final = 300
MAX_WORDS: Final = 24
_WORD: Final = re.compile(r"[^\W_]+")
_ESCAPES: Final = re.compile(r"\\(.)")


def fold(text: str) -> str:
    if text.isascii():
        return " ".join(text.lower().split())
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(plain.lower().split())


def rows_of(command: list[str]) -> Iterator[list[str]]:
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        assert process.stdout
        for line in process.stdout:
            yield line.rstrip("\n").split("\t")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--psql", required=True)
    parser.add_argument("--names", required=True)
    args = parser.parse_args()
    psql = [args.psql, "-d", "lae_i320", "-Xqc"]
    started = time.perf_counter()
    entity: dict[str, tuple[str, str]] = {}
    found: dict[str, set[str]] = {}
    for eid, uri, kind, default, labels in rows_of(
        [*psql, "copy (select eid, uri, type, default_label, labels from ent) to stdout"]
    ):
        entity[uri] = (eid, kind)
        texts = [_ESCAPES.sub(r"\1", default)]
        texts += [v for v in json.loads(labels.replace("\\\\", "\\")).values() if v]
        found[eid] = {fold(t[:MAX_NAME]) for t in texts}
    print("entities", len(entity), round(time.perf_counter() - started), flush=True)
    unknown = 0
    with open(args.names, encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            uri, _, literal = line.rstrip("\n").partition("\t")
            known = entity.get(uri[1:-1])
            if known is None:
                unknown += 1
                continue
            end = literal.rfind('"')
            if end > 0:
                found[known[0]].add(fold(literal[1:end][:MAX_NAME]))
    kinds = {eid: kind for eid, kind in entity.values()}
    print("names read, unknown", unknown, round(time.perf_counter() - started), flush=True)
    writers = [
        subprocess.Popen([*psql, f"copy {t} from stdin"], stdin=subprocess.PIPE, text=True)
        for t in ("names", "name_words")
    ]
    names, words = (w.stdin for w in writers)
    assert names and words
    count = [0, 0]
    for eid, texts_found in found.items():
        kind = kinds[eid]
        for name in texts_found:
            parts = _WORD.findall(name)[:MAX_WORDS]
            if not parts:
                continue
            clean = name.replace("\\", "\\\\")
            names.write(f"{eid}\t{kind}\t{clean}\t{len(name)}\n")
            count[0] += 1
            seen = set()
            for index, word in enumerate(parts):
                if word not in seen:
                    seen.add(word)
                    rank = len(name) + (NOT_AT_START if index else 0)
                    words.write(f"{eid}\t{kind}\t{word}\t{rank}\n")
                    count[1] += 1
    names.close()
    words.close()
    codes = [w.wait() for w in writers]
    print("names", count[0], "words", count[1], codes, round(time.perf_counter() - started))


if __name__ == "__main__":
    main()
