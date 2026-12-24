"""Exports the published records twice over: as the index has them, and the spike's extra triples.

One read-only pass over ``records`` (no lock on ``outbox_events``, unlike ``lae bootstrap
export-nt``: nothing here has to agree with the sync worker's watermark). Each worker expands a
batch with the production expansion and appends to two gzip files:

- ``records.nq.gz``: the lines ``export-nt`` would write;
- ``flat.nq.gz``: per record, computed from those same lines (``flatten``):

  - ``<r> ix:record <class>``: the marker, once per published record;
  - ``<r> ix:classified_as|made_of|carried_out_by|language <value>``: the facet value itself, once,
    where today's query walks up to four steps (``lae.search.facets.REFERENCE_FACETS``);
  - ``<r> ix:has_iiif true``; ``<r> ix:begin|end <year>``: earliest begin and latest end, integers;
  - ``<r> ix:word "w"``: each distinct word of its label, names and identifiers;
  - ``<r> ix:len <n>``: length of its shortest such text, the rank of ``today``'s page query.

    uv run --project backend python scripts/perf/spike/export_shape.py \\
        --dsn postgresql:///lae_i56 --out /tmp/lae-i320/export --workers 8 --nice 10
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import multiprocessing
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Final

import asyncpg

from lae.bootstrap.export import RECORDS_SQL, expand_record
from lae.rdf.index_form import index_lines
from lae.search.facets import BEGIN_PATHS, END_PATHS, REFERENCE_FACETS, REPRESENTATION

IX: Final = "urn:lae:index:"
CRM: Final = "http://www.cidoc-crm.org/cidoc-crm/"
RDF_TYPE: Final = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
LABEL: Final = "http://www.w3.org/2000/01/rdf-schema#label"
INTEGER: Final = "http://www.w3.org/2001/XMLSchema#integer"
_LINE: Final = re.compile(r"(<[^>]*>|_:\S+) <([^>]*)> (.*) \.", re.DOTALL)
_WORD: Final = re.compile(r"[^\W_]+")
_YEAR: Final = re.compile(r'"(-?)0*(\d+)-')
_ESCAPE: Final = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|(.))", re.DOTALL)
_PLAIN: Final = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}


def _steps(paths: tuple[str, ...]) -> list[list[str]]:
    return [[CRM + step.removeprefix("crm:") for step in path.split("/")] for path in paths]


_FACETS: Final = {name: _steps(paths) for name, paths in REFERENCE_FACETS.items()}
_BEGIN: Final = _steps(BEGIN_PATHS)
_END: Final = _steps(END_PATHS)
_REPRESENTATION: Final = CRM + REPRESENTATION.removeprefix("crm:")


def text_of(term: str) -> str:
    """The value of an N-Triples literal."""
    body = term[1 : term.rindex('"')]
    if "\\" not in body:
        return body
    return _ESCAPE.sub(
        lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else _PLAIN.get(m[3], m[3]), body
    )


def flatten(uri: str, lines: list[str]) -> list[str]:
    """The extra triples of one record, from its own N-Triples lines."""
    graph: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for line in lines:
        match = _LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"not a triple: {line[:200]}")
        graph[match[1]][match[2]].append(match[3])
    root = f"<{uri}>"

    def follow(steps: list[str]) -> set[str]:
        at = {root}
        for step in steps:
            at = {o for s in at if s in graph for o in graph[s].get(step, ())}
        return at

    out = [f"{root} <{IX}record> {klass} ." for klass in graph[root][RDF_TYPE]]
    for name, paths in _FACETS.items():
        values = {v for steps in paths for v in follow(steps) if v.startswith("<")}
        out += [f"{root} <{IX}{name}> {value} ." for value in sorted(values)]
    if graph[root].get(_REPRESENTATION):
        out.append(f'{root} <{IX}has_iiif> "true"^^<http://www.w3.org/2001/XMLSchema#boolean> .')
    for name, paths, pick in (("begin", _BEGIN, min), ("end", _END, max)):
        found = [_YEAR.match(v) for steps in paths for v in follow(steps)]
        years = [int(m[1] + m[2]) for m in found if m]
        if years:
            out.append(f'{root} <{IX}{name}> "{pick(years)}"^^<{INTEGER}> .')
    texts = {v for v in graph[root].get(LABEL, ()) if v.startswith('"')}
    texts |= {
        v
        for v in follow([CRM + "P1_is_identified_by", CRM + "P190_has_symbolic_content"])
        if v.startswith('"')
    }
    plain = [text_of(t) for t in texts]
    words = {w for t in plain for w in _WORD.findall(t.lower())}
    out += [f'{root} <{IX}word> "{word}" .' for word in sorted(words)]
    if plain:
        out.append(f'{root} <{IX}len> "{min(map(len, plain))}"^^<{INTEGER}> .')
    return out


def work(rows: list[tuple[str, str, int]]) -> tuple[bytes, bytes, int, int, int, float]:
    records: list[str] = []
    flat: list[str] = []
    failed = 0
    flat_s = 0.0
    for uri, text, version in rows:
        try:
            lines, _ = expand_record(uri, text, version)
        except Exception:  # the production export reports it and goes on
            failed += 1
            continue
        started = time.process_time()
        flat += flatten(uri, lines)
        flat_s += time.process_time() - started
        records += index_lines(lines)

    def pack(lines: list[str]) -> bytes:
        return gzip.compress("".join(f"{x}\n" for x in lines).encode(), compresslevel=1, mtime=0)

    return pack(records), pack(flat), len(records), len(flat), failed, flat_s


async def run(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    conn = await asyncpg.connect(args.dsn, server_settings={"default_transaction_read_only": "on"})
    sums = [0, 0, 0]
    flat_s = 0.0
    seen = 0
    loop = asyncio.get_running_loop()
    with (
        (args.out / "records.nq.gz").open("wb") as records,
        (args.out / "flat.nq.gz").open("wb") as flat,
        ProcessPoolExecutor(
            args.workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=os.nice,
            initargs=(args.nice,),
        ) as pool,
    ):
        pending: set[asyncio.Future[tuple[bytes, bytes, int, int, int, float]]] = set()

        def collect(done: set[asyncio.Future[tuple[bytes, bytes, int, int, int, float]]]) -> None:
            nonlocal flat_s
            for future in done:
                a, b, *counts, seconds = future.result()
                records.write(a)
                flat.write(b)
                flat_s += seconds
                for i, count in enumerate(counts):
                    sums[i] += count

        async with conn.transaction(isolation="repeatable_read", readonly=True):
            cursor = await conn.cursor(RECORDS_SQL)
            while rows := await cursor.fetch(500):
                seen += len(rows)
                batch = [tuple(r) for r in rows]
                pending.add(loop.run_in_executor(pool, work, batch))
                if len(pending) >= 3 * args.workers:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    collect(done)
                if seen % 250_000 == 0:
                    print(seen, round(time.perf_counter() - started), flush=True)
                if args.limit and seen >= args.limit:
                    break
        if pending:
            done, _ = await asyncio.wait(pending)
            collect(done)
    await conn.close()
    print(
        f"records {seen}, failed {sums[2]}, triples {sums[0]}, extra triples {sums[1]}, "
        f"extra CPU {flat_s:.0f} s, wall {time.perf_counter() - started:.0f} s"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--nice", type=int, default=10)
    parser.add_argument("--limit", type=int, default=0)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
