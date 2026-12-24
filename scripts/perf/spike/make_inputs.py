"""Inputs of the autocomplete and search spike: prefixes and searches drawn from real labels.

Reads ``entity_labels`` (one ``TABLESAMPLE``, read-only transaction) and writes one JSON file with
three lists, both deterministic for a sample:

- ``autocomplete``: ``{"q", "types"}``, prefixes of 2-8 characters of label words (every length
  equally often), ``types`` rotating through ``Person,Group``, ``Place`` and ``Type``;
- ``autocomplete_several``: the same with two or three words, the last one incomplete;
- ``search``: ``{"shape", "q", "classes", "classified_as", "date_from", "date_to", "page"}``, the
  shapes of ``SHAPES`` in rotation.

Words are drawn from random labels, so a word is as likely as it is frequent; ``common`` takes one
of the 60 most frequent words of the sample.

    uv run --project backend python scripts/perf/spike/make_inputs.py \\
        --dsn postgresql:///lae_i56 --facet-values facet_values.json --out inputs.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any, Final

import asyncpg

SHAPES: Final = (
    "landing",
    "class_only",
    "class_facet",
    "word",
    "common",
    "two_words",
    "three_words",
    "word_class",
    "word_facet",
    "word_dates",
)
TYPE_GROUPS: Final = (["Person", "Group"], ["Place"], ["Type"])
BROWSE: Final = (
    "LinguisticObject",
    "HumanMadeObject",
    "Person",
    "DigitalObject",
    "Group",
    "Place",
    "Type",
    "Set",
    "VisualItem",
    "Activity",
)
_WORD: Final = re.compile(r"[^\W_]+")


async def labels(dsn: str) -> list[tuple[str, str, str]]:
    conn = await asyncpg.connect(dsn, server_settings={"default_transaction_read_only": "on"})
    try:
        rows = await conn.fetch(
            "SELECT uri, default_label, type, source FROM entity_labels "
            "TABLESAMPLE SYSTEM (3) REPEATABLE (320) WHERE default_label <> ''"
        )
    finally:
        await conn.close()
    return [(r[1], r[2], r[3]) for r in sorted(rows)]


def autocomplete_inputs(
    rows: list[tuple[str, str, str]], count: int, rng: random.Random
) -> list[dict[str, Any]]:
    pools = [[label for label, kind, _ in rows if kind in group] for group in TYPE_GROUPS]
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    misses = 0
    while len(found) < count:
        group = len(found) % len(TYPE_GROUPS)
        length = 2 + (len(found) // len(TYPE_GROUPS)) % 7
        words = [w for w in _WORD.findall(rng.choice(pools[group])) if len(w) >= length]
        if not words:
            continue
        prefix = rng.choice(words)[:length].lower()
        if (prefix, group) in seen and misses < 200:  # two letters run out: then repeat
            misses += 1
            continue
        misses = 0
        seen.add((prefix, group))
        found.append({"q": prefix, "types": TYPE_GROUPS[group]})
    return found


def several_words(
    rows: list[tuple[str, str, str]], count: int, rng: random.Random
) -> list[dict[str, Any]]:
    """Two or three words of a label as someone types them: the last one cut short."""
    pools = [[label for label, kind, _ in rows if kind in group] for group in TYPE_GROUPS]
    found: list[dict[str, Any]] = []
    while len(found) < count:
        group = len(found) % len(TYPE_GROUPS)
        words = _WORD.findall(rng.choice(pools[group]).lower())[: rng.randint(2, 3)]
        if len(words) < 2:
            continue
        words[-1] = words[-1][: rng.randint(1, len(words[-1]))]
        found.append({"q": " ".join(words), "types": TYPE_GROUPS[group]})
    return found


def search_inputs(
    rows: list[tuple[str, str, str]], values: list[str], count: int, rng: random.Random
) -> list[dict[str, Any]]:
    local = [(label, kind) for label, kind, source in rows if source == "local"]
    frequency = Counter(w.lower() for label, _ in local for w in set(_WORD.findall(label)))
    common = [w for w, _ in frequency.most_common(60) if len(w) >= 2]
    found: list[dict[str, Any]] = []
    while len(found) < count:
        shape = SHAPES[len(found) % len(SHAPES)]
        label, kind = rng.choice(local)
        every = _WORD.findall(label)
        words = [w for w in every if len(w) >= 3]
        item: dict[str, Any] = {"shape": shape, "q": "", "page": 1}
        if shape == "landing":
            item["page"] = rng.randint(1, 20)
        elif shape == "class_only":
            item |= {"classes": [rng.choice(BROWSE)], "page": rng.randint(1, 20)}
        elif shape == "class_facet":
            item |= {"classes": ["HumanMadeObject"], "classified_as": [rng.choice(values)]}
        elif shape == "common":
            item["q"] = rng.choice(common)
        elif shape in ("two_words", "three_words"):
            size = 2 if shape == "two_words" else 3
            if len(every) < size or len(every[size - 1]) < 3:
                continue
            start = rng.randrange(len(every) - size + 1)
            chosen = every[start : start + size]
            chosen[-1] = chosen[-1][: rng.randint(3, max(3, len(chosen[-1])))]
            item["q"] = " ".join(chosen)
        else:
            if not words:
                continue
            item["q"] = rng.choice(words)
            if shape == "word_class":
                item["classes"] = [kind]
            if shape == "word_facet":
                item["classified_as"] = [rng.choice(values)]
            if shape == "word_dates":
                start = rng.randrange(1000, 2000, 100)
                item |= {"date_from": start, "date_to": start + 99}
        found.append(item)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--facet-values", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=6000)
    args = parser.parse_args()
    rows = asyncio.run(labels(args.dsn))
    values = json.loads(args.facet_values.read_text())
    out: dict[str, Any] = {
        "labels_sampled": len(rows),
        "autocomplete": autocomplete_inputs(rows, args.count, random.Random(1)),
        "autocomplete_several": several_words(rows, args.count, random.Random(4)),
        "search": search_inputs(rows, values, args.count, random.Random(2)),
    }
    args.out.write_text(json.dumps(out, ensure_ascii=False))
    print(len(rows), len(out["autocomplete"]), len(out["search"]))


if __name__ == "__main__":
    main()
