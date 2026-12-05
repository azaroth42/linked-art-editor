"""``lae export loud`` on the golden corpus (Step 2.19).

Every corpus record is stored as a published record (internal node IRIs assigned, as the editor
does), beside a never-published record, a deleted one and a merged one. The export must hold
every published corpus record in the JSON-LD file and (unless it cannot be RDF) in the N-Triples
file, no ``/node/`` IRI of a record anywhere, no never-published or tombstoned data, the
tombstones listed, valid N-Triples, and be byte-for-byte the same when run again, with or
without worker processes.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import orjson
import pyoxigraph as ox
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from lae import settings as settings_module
from lae.cli import build_parser
from lae.corpus import iter_corpus
from lae.db.models import RecordStatus
from lae.export import cli as export_cli
from lae.export.loud import (
    MANIFEST_FILE,
    RECORDS_FILE,
    TOMBSTONES_FILE,
    TRIPLES_FILE,
    export_loud,
)
from lae.projection import assign_node_iris
from tests.api.conftest import BASE_URI, id_of, insert_record, new_uri, titled_record
from tests.auth.conftest import make_settings

NODE_IRI = re.compile(re.escape(BASE_URI) + r"[0-9a-f-]{36}/node/")
AAT_PAINTING = "http://vocab.getty.edu/aat/300033618"
DATA_FILES = (RECORDS_FILE, TRIPLES_FILE, TOMBSTONES_FILE)


def read_lines(path: Path) -> list[str]:
    return gzip.decompress(path.read_bytes()).decode("utf-8").splitlines()


def published_corpus() -> list[tuple[str, dict[str, Any]]]:
    """Every corpus record moved to a fresh URI, with internal node IRIs."""
    records = []
    for path, data in iter_corpus():
        uri = new_uri()
        moved = dict(data)
        moved["id"] = uri
        records.append((path.name, assign_node_iris(moved, uri)))
    return records


async def load(engine: AsyncEngine) -> dict[str, Any]:
    corpus = published_corpus()
    for _, data in corpus:
        await insert_record(engine, data, version=1)
    draft_uri = new_uri()
    await insert_record(
        engine, titled_record(draft_uri, "Zqdraftonly", "Zqbrouillon", AAT_PAINTING), version=0
    )
    target = titled_record(new_uri(), "Zqtarget", "Zqcible", AAT_PAINTING)
    await insert_record(engine, target, version=1)
    deleted = titled_record(new_uri(), "Zqdeleted", "Zqsupprime", AAT_PAINTING)
    await insert_record(engine, deleted, version=2, status=RecordStatus.DELETED)
    merged = titled_record(new_uri(), "Zqmerged", "Zqfusionne", AAT_PAINTING)
    await insert_record(
        engine, merged, version=3, status=RecordStatus.MERGED, merged_into=id_of(target["id"])
    )
    return {
        "corpus": [data for _, data in corpus],
        "draft": draft_uri,
        "target": target["id"],
        "deleted": deleted["id"],
        "merged": merged["id"],
    }


async def test_the_loud_export_of_the_corpus(
    db_url: str, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    loaded = await load(db_engine)
    settings = make_settings(db_url, base_uri=BASE_URI)
    manifest = await export_loud(tmp_path / "a", settings=settings, workers=0, batch=50)

    out = tmp_path / "a"
    records = [orjson.loads(line) for line in read_lines(out / RECORDS_FILE)]
    by_uri = {record["id"]: record for record in records}
    triples = read_lines(out / TRIPLES_FILE)
    tombstones = [json.loads(line) for line in read_lines(out / TOMBSTONES_FILE)]

    # Published records only, in URI order, each a standalone JSON-LD document.
    assert [record["id"] for record in records] == sorted(by_uri)
    assert manifest["records"] == len(records)
    for data in loaded["corpus"]:
        assert data["id"] in by_uri
    assert loaded["target"] in by_uri
    for gone in (loaded["draft"], loaded["deleted"], loaded["merged"]):
        assert gone not in by_uri
    for record in records:
        assert next(iter(record)) == "@context"

    # No internal node IRI anywhere; embedded nodes are anonymous / blank nodes.
    raw_json = gzip.decompress((out / RECORDS_FILE).read_bytes()).decode()
    raw_nt = "\n".join(triples)
    assert not NODE_IRI.search(raw_json)
    assert not NODE_IRI.search(raw_nt)
    assert "Zqdraftonly" not in raw_json + raw_nt
    assert "Zqdeleted" not in raw_json + raw_nt and "Zqmerged" not in raw_json + raw_nt
    target_hex = id_of(loaded["target"]).hex
    assert f"_:r{target_hex}b" in raw_nt
    assert "Zqtarget" in raw_nt

    # Valid N-Triples; every record that is not a listed failure has its triples.
    parsed = list(ox.parse(raw_nt.encode(), format=ox.RdfFormat.N_TRIPLES))
    assert len(parsed) == manifest["triples"] == len(triples)
    subjects = {str(quad.subject) for quad in parsed}
    failed = {failure["uri"] for failure in manifest["failures"] if failure["code"] == "not_rdf"}
    for data in loaded["corpus"]:
        assert f"<{data['id']}>" in subjects or data["id"] in failed, data["id"]
    corpus_failed = failed & {data["id"] for data in loaded["corpus"]}
    assert len(corpus_failed) <= len(loaded["corpus"]) // 10, sorted(corpus_failed)
    assert manifest["records_in_ntriples"] == manifest["records"] - len(failed)

    # Tombstones are listed, with the merge target.
    listed = {entry["id"]: entry for entry in tombstones}
    assert listed[loaded["deleted"]] == {"id": loaded["deleted"], "status": "deleted"}
    assert listed[loaded["merged"]] == {
        "id": loaded["merged"],
        "status": "merged",
        "merged_into": loaded["target"],
    }
    assert loaded["draft"] not in listed

    # The manifest describes the files.
    written = json.loads((out / MANIFEST_FILE).read_text())
    assert written["files"].keys() == set(DATA_FILES)
    for name in DATA_FILES:
        content = (out / name).read_bytes()
        assert written["files"][name] == {
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        }
    assert not list(out.glob("*.partial"))

    # Deterministic: again, and with worker processes, byte for byte.
    await export_loud(tmp_path / "b", settings=settings, workers=0, batch=50)
    await export_loud(tmp_path / "c", settings=settings, workers=2, batch=50)
    for name in DATA_FILES:
        first = (out / name).read_bytes()
        assert (tmp_path / "b" / name).read_bytes() == first, name
        assert (tmp_path / "c" / name).read_bytes() == first, name


async def test_the_cli_writes_the_export(
    db_url: str,
    db_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    uri = new_uri()
    await insert_record(db_engine, titled_record(uri, "Zqcli", "Zqcli", AAT_PAINTING), version=1)
    monkeypatch.setenv("LAE_DATABASE_URL", db_url)
    monkeypatch.setenv("LAE_BASE_URI", BASE_URI)
    settings_module.get_settings.cache_clear()
    try:
        args = build_parser().parse_args(
            ["export", "loud", "--out", str(tmp_path / "out"), "--workers", "0"]
        )
        code = await asyncio.to_thread(export_cli.run, args)
    finally:
        settings_module.get_settings.cache_clear()
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["records"] >= 1
    assert code in (0, 1)
    assert code == (0 if summary["records_in_ntriples"] == summary["records"] else 1)
    assert (tmp_path / "out" / MANIFEST_FILE).exists()
