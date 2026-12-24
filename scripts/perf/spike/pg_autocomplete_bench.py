"""Times candidate autocomplete designs in the spike's own PostgreSQL database.

The designs read the tables of ``load_names.py``. ``--clients`` workers share a pool of 25
connections (the API's 10 + 15), so a client may wait for a connection, as a request would.
Every design answers the 20 best entities of the requested classes, by ``rank_key``.

``--write`` instead times replacing one entity's names, one transaction per publish.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Final

import asyncpg
from load_names import NOT_AT_START, fold
from qlever_bench import stats

LIMIT: Final = 20
FETCH: Final = 60
"""Rows read per class before duplicates of an entity (several names) are dropped."""

_WORD: Final = re.compile(r"[^\W_]+")

_ANSWER: Final = f"""
SELECT e.uri, e.type, e.default_label, min(h.rank) AS best
FROM unnest($1::text[]) AS t(type) CROSS JOIN LATERAL ({{inner}}) h JOIN ent e USING (eid)
GROUP BY e.eid ORDER BY best, e.uri LIMIT {LIMIT}
"""


def like(text: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", text)


def ladder(q: str, steps: int) -> tuple[str, list[str]]:
    """Equality on ``left(word, n)`` up to ``steps`` letters: the index is already in rank order.

    Longer prefixes read their range of ``word`` and sort. The last typed word may be short, so
    the longest word is the one looked up; the others are checked against the name.
    """
    words = _WORD.findall(q)
    word = max(words, key=len)
    args: list[str] = [word]
    if len(word) <= steps:
        where = f"left(w.word, {len(word)}) = $2"
    else:
        where = "w.word >= $2 AND w.word < $3"
        args.append(word + "\U0010ffff")
    rank = "w.rank"
    if len(words) > 1:
        checks = []
        for other in words:
            if other != word:
                args.append(rf"\m{other}")
                checks.append(f"n.folded ~ ${len(args) + 1}")
        args.append(like(q) + "%")
        rank = f"(CASE WHEN n.folded LIKE ${len(args) + 1} THEN 0 ELSE {NOT_AT_START} END + n.len)"
        inner = (
            f"SELECT w.eid, {rank} AS rank FROM name_words w JOIN names n USING (eid) "
            f"WHERE w.type = t.type AND {where} AND {' AND '.join(checks)} "
            f"ORDER BY 2, 1 LIMIT {FETCH}"
        )
    else:
        inner = (
            f"SELECT w.eid, w.rank FROM name_words w WHERE w.type = t.type AND {where} "
            f"ORDER BY w.rank, w.eid LIMIT {FETCH}"
        )
    return _ANSWER.format(inner=inner), args


def starts(q: str) -> tuple[str, list[str]]:
    """The name itself starts with the text typed (``text_pattern_ops``-style range, sorted)."""
    inner = (
        "SELECT n.eid, n.len AS rank FROM names n WHERE n.type = t.type AND n.folded >= $2 "
        f"AND n.folded < $3 ORDER BY n.len, n.eid LIMIT {FETCH}"
    )
    return _ANSWER.format(inner=inner), [q, q + "\U0010ffff"]


TSV: Final = r"array_to_tsvector(array_remove(regexp_split_to_array(n.folded, '[\W_]+'), ''))"


def words_gin(q: str) -> tuple[str, list[str]]:
    """Names with every typed word: a GIN index over the words of a name intersects them.

    A last word of one or two letters is not looked up (it would read a large part of the index)
    but checked against the name.
    """
    words = _WORD.findall(q)
    *whole, last = words
    terms = [f"'{w}'" for w in whole]
    check = "true"
    params: list[str] = []
    if len(last) > 2 or not whole:
        terms.append(f"'{last}':*")
    else:
        params.append(rf"\m{last}")
        check = "n.folded ~ $4"
    inner = (
        f"SELECT n.eid, CASE WHEN n.folded LIKE $3 THEN 0 ELSE {NOT_AT_START} END + n.len "
        f"AS rank FROM names n WHERE n.type = t.type AND {TSV} @@ $2::text::tsquery "
        f"AND {check} ORDER BY 2, 1 LIMIT {FETCH}"
    )
    return _ANSWER.format(inner=inner), [" & ".join(terms), like(q) + "%", *params]


def steps(q: str) -> list[tuple[str, list[str]]]:
    """The proposed design: one word from ``name_words``; several from ``names`` by its start,
    and only if that gives fewer than ``LIMIT`` entities, by its words."""
    if len(_WORD.findall(q)) == 1:
        return [ladder(q, 3)]
    return [starts(q), words_gin(q)]


def words_stored(q: str) -> tuple[str, list[str]]:
    """``words_gin`` on a stored ``tsvector`` (``names2.tsv``) that also holds the class."""
    *whole, last = _WORD.findall(q)
    terms = [f"'{w}'" for w in whole]
    check = "true"
    params: list[str] = []
    if len(last) > 2:
        terms.append(f"'{last}':*")
    else:
        params.append(rf"\m{last}")
        check = "n.folded ~ $4"
    inner = (
        f"SELECT n.eid, CASE WHEN n.folded LIKE $3 THEN 0 ELSE {NOT_AT_START} END + n.len "
        "AS rank FROM names2 n "
        "WHERE n.tsv @@ ($2::text || quote_literal('~' || t.type))::tsquery "
        f"AND {check} ORDER BY 2, 1 LIMIT {FETCH}"
    )
    return _ANSWER.format(inner=inner), [" & ".join([*terms, ""]), like(q) + "%", *params]


def steps_stored(q: str) -> list[tuple[str, list[str]]]:
    """``steps`` with the stored words, and no search by word when all whole words are
    initials: those are on too many names."""
    words = _WORD.findall(q)
    if len(words) == 1:
        return [ladder(q, 3)]
    if max(map(len, words[:-1])) < 2:
        return [starts(q)]
    return [starts(q), words_stored(q)]


def trigram(q: str) -> tuple[str, list[str]]:
    """``pg_trgm``: some word of the name starts with each typed word."""
    words = _WORD.findall(q)
    checks = " AND ".join(f"n.folded ~ ${i + 2}" for i in range(len(words)))
    start = f"${len(words) + 2}"
    inner = (
        f"SELECT n.eid, CASE WHEN n.folded LIKE {start} THEN 0 ELSE {NOT_AT_START} END + n.len "
        f"AS rank FROM names n WHERE n.type = t.type AND {checks} ORDER BY 2, 1 LIMIT {FETCH}"
    )
    return _ANSWER.format(inner=inner), [*(rf"\m{w}" for w in words), like(q) + "%"]


DESIGNS: Final[dict[str, Any]] = {
    "range": lambda q: ladder(q, 0),
    "ladder3": lambda q: ladder(q, 3),
    "ladder4": lambda q: ladder(q, 4),
    "ladder6": lambda q: ladder(q, 6),
    "starts": starts,
    "words_gin": words_gin,
    "steps": steps,
    "steps_stored": steps_stored,
    "trigram": trigram,
}


async def bench(args: argparse.Namespace) -> dict[str, Any]:
    inputs = json.loads(args.inputs.read_text())[args.kind]
    inputs = inputs[args.skip : args.skip + args.queries]
    if args.all_types:
        inputs = [i | {"types": args.all_types.split(",")} for i in inputs]
    if args.max_len:
        inputs = [i for i in inputs if len(i["q"]) <= args.max_len]
    design = DESIGNS[args.design]
    pool = await asyncpg.create_pool(args.dsn, min_size=10, max_size=25)
    rows: list[tuple[int, float, int, str]] = []
    position = iter(inputs)

    async def worker() -> None:
        for item in position:
            q = fold(item["q"])
            if not _WORD.findall(q):
                continue
            queries = design(q)
            if isinstance(queries, tuple):
                queries = [queries]
            started = time.perf_counter()
            async with pool.acquire() as conn:
                try:
                    for sql, params in queries:
                        found = await conn.fetch(sql, item["types"], *params, timeout=10)
                        if len(found) >= LIMIT:
                            break
                    outcome = "ok"
                except (TimeoutError, asyncpg.PostgresError) as error:
                    found, outcome = [], type(error).__name__
            ms = (time.perf_counter() - started) * 1000
            rows.append((len(item["q"]), ms, len(found), outcome))
            if ms > args.show_slow:
                print(f"{ms:8.1f} ms {len(found):3} {item['q']!r} {item['types']}")

    load = os.getloadavg()[0]
    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(args.clients)))
    wall = time.perf_counter() - started
    await pool.close()
    lengths = sorted({r[0] for r in rows}) if args.kind == "autocomplete" else []
    return {
        "design": args.design,
        "label": args.label,
        "kind": args.kind,
        "clients": args.clients,
        "n": len(rows),
        "per_s": round(len(rows) / wall, 1),
        "load": [round(load, 1), round(os.getloadavg()[0], 1)],
        "failed": sum(1 for r in rows if r[3] != "ok"),
        "empty": sum(1 for r in rows if r[2] == 0),
        "all": stats([r[1] for r in rows]),
        "by_length": {n: stats([r[1] for r in rows if r[0] == n]) for n in lengths},
    }


async def write(args: argparse.Namespace) -> dict[str, Any]:
    """Replace the names of random entities in the logged tables of ``--write`` (``names2_l``,
    ``name_words_l``: a tenth of the entities, with every index of the proposed design)."""
    conn = await asyncpg.connect(args.dsn)
    top = await conn.fetchval("SELECT max(eid) FROM ent")
    rng = random.Random(3)
    times: list[float] = []
    sizes: list[int] = []
    while len(times) < args.queries:
        eid = rng.randint(1, top // 10) * 10
        names = await conn.fetch(
            "SELECT eid, type, folded, len, tsv::text FROM names2_l WHERE eid = $1", eid
        )
        words = await conn.fetch(
            "SELECT eid, type, word, rank FROM name_words_l WHERE eid = $1", eid
        )
        if not names:
            continue
        started = time.perf_counter()
        async with conn.transaction():
            await conn.execute("DELETE FROM names2_l WHERE eid = $1", eid)
            await conn.execute("DELETE FROM name_words_l WHERE eid = $1", eid)
            await conn.executemany(
                "INSERT INTO names2_l VALUES ($1, $2, $3, $4, $5::text::tsvector)",
                [tuple(r) for r in names],
            )
            await conn.executemany(
                "INSERT INTO name_words_l VALUES ($1, $2, $3, $4)", [tuple(r) for r in words]
            )
        times.append((time.perf_counter() - started) * 1000)
        sizes.append(len(words))
    await conn.close()
    return {"write": stats(times), "words": stats([float(s) for s in sizes]), "label": args.label}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default="postgresql://localhost/lae_i320")
    parser.add_argument("--design", choices=sorted(DESIGNS), default="ladder3")
    parser.add_argument("--kind", default="autocomplete")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--queries", type=int, default=1000)
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--max-len", type=int, default=0)
    parser.add_argument("--all-types", help="comma list: ask for these classes in every query")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--inputs", type=Path, default=Path("/tmp/lae-i320/inputs.json"))
    parser.add_argument("--out", type=Path, default=Path("/tmp/lae-i320/results/pg.jsonl"))
    parser.add_argument("--show-slow", type=float, default=1e9, help="print queries above (ms)")
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    if not args.dsn.endswith("/lae_i320"):
        raise SystemExit("only against the spike's own database")
    summary = asyncio.run(write(args) if args.write else bench(args))
    summary["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with args.out.open("a") as handle:
        handle.write(json.dumps(summary) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
