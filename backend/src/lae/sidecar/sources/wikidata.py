"""The Wikidata subset from an existing LUX LMDB export (Phase 2 Step 2.14). No dump streaming.

LUX maps the Wikidata entities its records cite to Linked Art and caches them; it exports that
cache as an LMDB store in one of two layouts, both read here (``open_store`` tells them apart):

- ``lux export --type external --format lmdb`` / ``lux export --cache recordcache --source
  wikidata --format lmdb``: the *distribution store* of ``lux_pipeline/storage/distribution.py``,
  named databases ``data`` (key → zlib-compressed JSON), ``index`` and ``meta`` (``b"store"`` →
  JSON with ``keys``: ``uuid`` or ``text``). Text keys are ``<source>:<identifier>``; an
  ``external`` store holds every external source, so only the ``wikidata:`` keys are read.
- ``make_wikidata_lmdb.py``: named databases ``data`` (5-byte key: the Q number as a big-endian
  uint32 and a type character → zlib JSON), ``index`` and ``types``. Every record is Wikidata.

A value is the mapped record, or a cache entry ``{"data": <record>, ...}``; ``wikidata_records``
yields the record. ``export_jsonl`` writes them one per line for ``lae sidecar load wikidata``,
optionally only some classes and at most ``limit``.

The guide names ``lux_pipeline/storage/idmap/lmdb.TabLmdb``, but that class is the codec of LUX's
identifier maps (string → tab-separated strings); neither export layout uses it. What is copied
is the read side of ``DistributionStore`` (``lux/data-pipeline/lux_pipeline/storage/
distribution.py`` @ 57bb5f2e: its database names, ``meta`` key and zlib values) and the key
layout of ``make_wikidata_lmdb.py`` @ 57bb5f2e (ADR-0057).
"""

# Vendored from lux/data-pipeline/lux_pipeline/storage/distribution.py @ 57bb5f2e (reader only)

from __future__ import annotations

import json
import zlib
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import lmdb
import orjson

DATA_DB: Final = b"data"
INDEX_DB: Final = b"index"
META_DB: Final = b"meta"
TYPES_DB: Final = b"types"
META_KEY: Final = b"store"
SOURCE: Final = "wikidata"
TEXT_PREFIX: Final = b"wikidata:"

DISTRIBUTION: Final = "distribution"
WIKIDATA_STORE: Final = "make_wikidata_lmdb"


@dataclass
class Store:
    """An open LMDB export: its environment, data database and layout."""

    env: Any
    data: Any
    layout: str
    """``distribution`` or ``make_wikidata_lmdb``."""
    key_format: str
    """``text``, ``uuid`` or ``qid`` (the 5-byte keys of ``make_wikidata_lmdb.py``)."""


def _open_db(env: Any, name: bytes) -> Any | None:
    try:
        return env.open_db(name, create=False)
    except lmdb.NotFoundError:
        return None


@contextmanager
def open_store(path: Path) -> Iterator[Store]:
    """Open a LUX LMDB export read-only; raise ``ValueError`` if it is neither layout."""
    env = lmdb.open(str(path), max_dbs=4, readonly=True, lock=False, readahead=False)
    try:
        data = _open_db(env, DATA_DB)
        if data is None:
            raise ValueError(f"{path} has no 'data' database: not a LUX LMDB export")
        meta_db = _open_db(env, META_DB)
        if meta_db is not None:
            with env.begin() as txn:
                raw = txn.get(META_KEY, db=meta_db)
            meta = json.loads(raw) if raw else {}
            yield Store(env, data, DISTRIBUTION, str(meta.get("keys", "uuid")))
        elif _open_db(env, TYPES_DB) is not None:
            yield Store(env, data, WIKIDATA_STORE, "qid")
        else:
            raise ValueError(f"{path} has neither 'meta' nor 'types': unknown LMDB layout")
    finally:
        env.close()


def _record(value: Any) -> dict[str, Any] | None:
    record = orjson.loads(zlib.decompress(bytes(value)))
    if isinstance(record, dict) and "type" not in record and isinstance(record.get("data"), dict):
        record = record["data"]
    return record if isinstance(record, dict) else None


def wikidata_records(store: Store) -> Iterator[dict[str, Any]]:
    """Every Wikidata record of ``store``, in key order."""
    with store.env.begin(buffers=True) as txn:
        cursor = txn.cursor(db=store.data)
        if store.layout == DISTRIBUTION and store.key_format == "text":
            if not cursor.set_range(TEXT_PREFIX):
                return
            for key, value in cursor:
                if not bytes(key).startswith(TEXT_PREFIX):
                    break
                if (record := _record(value)) is not None:
                    yield record
            return
        for _key, value in cursor:
            if (record := _record(value)) is not None:
                yield record


def export_jsonl(
    path: Path, out: Path, *, classes: Collection[str] = (), limit: int | None = None
) -> dict[str, Any]:
    """Write the Wikidata records of the export at ``path`` to ``out`` as JSONL; return counts."""
    written = skipped = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with open_store(path) as store, out.open("w", encoding="utf-8") as handle:
        for record in wikidata_records(store):
            if classes and record.get("type") not in classes:
                skipped += 1
                continue
            if limit is not None and written >= limit:
                break
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1
        layout = store.layout
    return {
        "source": str(path),
        "layout": layout,
        "out": str(out),
        "written": written,
        "skipped_by_class": skipped,
    }
