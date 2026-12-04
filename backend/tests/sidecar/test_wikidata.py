"""The Wikidata adapter reads both LUX LMDB export layouts (built here, tiny)."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import lmdb
import pytest

from lae.sidecar.sources.wikidata import (
    DISTRIBUTION,
    WIKIDATA_STORE,
    export_jsonl,
    open_store,
    wikidata_records,
)

WD = "http://www.wikidata.org/entity/"


def record(qid: str, type_name: str, label: str) -> dict[str, Any]:
    return {
        "id": f"{WD}{qid}",
        "type": type_name,
        "_label": label,
        "identified_by": [{"type": "Name", "content": label}],
    }


def packed(value: Any) -> bytes:
    return zlib.compress(json.dumps(value).encode())


def distribution_store(path: Path, keys: str = "text") -> Path:
    env = lmdb.open(str(path), max_dbs=4, map_size=10 * 1024 * 1024)
    data, _, meta = (env.open_db(name) for name in (b"data", b"index", b"meta"))
    with env.begin(write=True) as txn:
        txn.put(b"store", json.dumps({"keys": keys}).encode(), db=meta)
        txn.put(b"aat:300111175", packed({"id": "http://vocab.getty.edu/aat/300111175"}), db=data)
        txn.put(
            b"wikidata:Q5598", packed({"data": record("Q5598", "Person", "Rembrandt")}), db=data
        )
        txn.put(b"wikidata:Q727", packed(record("Q727", "Place", "Amsterdam")), db=data)
        txn.put(b"yuag:1", packed({"id": "https://example.org/1", "type": "Person"}), db=data)
    env.close()
    return path


def wikidata_store(path: Path) -> Path:
    env = lmdb.open(str(path), max_dbs=4, map_size=10 * 1024 * 1024)
    data, _, _ = (env.open_db(name) for name in (b"data", b"index", b"types"))
    with env.begin(write=True) as txn:
        txn.put(struct.pack(">I", 5598) + b"P", packed(record("Q5598", "Person", "R")), db=data)
        txn.put(struct.pack(">I", 727) + b"L", packed(record("Q727", "Place", "A")), db=data)
    env.close()
    return path


def test_a_distribution_store_yields_only_its_wikidata_records(tmp_path: Path) -> None:
    path = distribution_store(tmp_path / "external.lmdb")
    with open_store(path) as store:
        assert (store.layout, store.key_format) == (DISTRIBUTION, "text")
        ids = [item["id"] for item in wikidata_records(store)]
    assert ids == [f"{WD}Q5598", f"{WD}Q727"]


def test_a_make_wikidata_lmdb_store_yields_every_record(tmp_path: Path) -> None:
    path = wikidata_store(tmp_path / "wikidata.lmdb")
    with open_store(path) as store:
        assert store.layout == WIKIDATA_STORE
        ids = [item["id"] for item in wikidata_records(store)]
    assert ids == [f"{WD}Q727", f"{WD}Q5598"]


def test_export_filters_classes_and_stops_at_the_limit(tmp_path: Path) -> None:
    path = distribution_store(tmp_path / "external.lmdb")
    out = tmp_path / "out" / "wikidata.jsonl"
    summary = export_jsonl(path, out, classes={"Person"})
    assert (summary["written"], summary["skipped_by_class"], summary["layout"]) == (
        1,
        1,
        DISTRIBUTION,
    )
    assert [json.loads(line)["id"] for line in out.read_text().splitlines()] == [f"{WD}Q5598"]
    assert export_jsonl(path, out, limit=1)["written"] == 1


def test_an_unknown_layout_is_refused(tmp_path: Path) -> None:
    env = lmdb.open(str(tmp_path / "other.lmdb"), max_dbs=4)
    env.open_db(b"data")
    env.close()
    with (
        pytest.raises(ValueError, match="unknown LMDB layout"),
        open_store(tmp_path / "other.lmdb"),
    ):
        pass
