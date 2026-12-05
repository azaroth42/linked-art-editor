"""The guide's Verify for Step 2.15 (contract 2.15 §5 test 45; **QLever** with
``LAE_TEST_QLEVER_PORT``, locally only).

``data/import/verify_1000.csv`` (``gen_verify_1000.py``): 1,000 rows, 950 new records (ten of
them duplicates of loaded records), 40 updates of loaded records and 10 bad rows with known codes.
Staged through the route, the duplicates decided ``create``, committed in five chunks, synced:
the index has the 950 new records and the 40 updates. The revert tombstones the 950, restores the
40 byte for byte, and the index follows. Both durations are printed (``VERIFY_TIMING``) for the
PR.

Each run makes the committed fixture its own (``this_run``, #281): the fixture's fixed ids become
fresh ones and every title gets the run's tag, so the ``store`` and ``qlever`` runs share no record
id and no duplicate-check label, and pass in one database in either order.
"""

from __future__ import annotations

import csv
import io
import json
import time
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.batch import errors
from lae.db.models import EntityLabel, Record, RecordStatus
from lae.projection import canonical_json
from lae.sync.qlever_client import QLeverClient
from tests.api.conftest import BASE_URI, id_of
from tests.batch.conftest import (
    Curated,
    StartQLever,
    act,
    bulk_load,
    commit_with,
    decide,
    import_items,
    index_all,
    new_uri,
    staged_import,
    sync,
    thing,
)
from tests.publish.conftest import Caller

pytestmark = pytest.mark.usefixtures("fresh_index")

DATA = Path(__file__).parent / "data" / "import"
CRM = "http://www.cidoc-crm.org/cidoc-crm/"


async def named(client: QLeverClient, prefix: str) -> int:
    """How many subjects of the index have a Name whose content starts with ``prefix``."""
    rows = await client.query(
        "SELECT (COUNT(DISTINCT ?s) AS ?c) WHERE { "
        f"?s <{CRM}P1_is_identified_by> ?n . ?n <{CRM}P190_has_symbolic_content> ?t . "
        f'FILTER(STRSTARTS(STR(?t), "{prefix}")) }}'
    )
    found: int = rows[0]["c"]
    return found


def this_run(content: bytes, expected: dict[str, Any]) -> tuple[bytes, dict[str, Any], str]:
    """The fixture made this run's own: ``(csv, expected, tag)``.

    Every id cell (the update targets, the rows naming no record and the rows repeating an
    update's id; all under ``BASE_URI``) becomes a fresh URI, the same fixed id always the same
    fresh one, so the repeats still repeat; every title ends in ``tag``. The rows, their order,
    their kinds and the codes they earn are the committed fixture's.
    """
    tag = uuid7().hex[-12:]
    fresh: dict[str, str] = {}
    rows = list(csv.reader(io.StringIO(content.decode())))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(rows[0])
    for row in rows[1:]:
        if row[0]:
            assert row[0].startswith(BASE_URI), row
            row[0] = fresh.setdefault(row[0], new_uri())
        row[1] = f"{row[1]} {tag}"
        writer.writerow(row)
    updates = {seq: fresh[uri] for seq, uri in expected["updates"].items()}
    assert len(set(updates.values())) == 40 and len(rows) == 1001
    return out.getvalue().encode(), {**expected, "updates": updates}, tag


def timing(step: str, seconds: float) -> None:
    print(f"VERIFY_TIMING {step}: {seconds:.2f} s")  # noqa: T201  (the PR records it)


async def test_import_1000_csv_rows_end_to_end_and_revert(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    backend: StartQLever | None,
) -> None:
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    content, expected, tag = this_run(
        (DATA / "verify_1000.csv").read_bytes(),
        json.loads((DATA / "verify_1000.json").read_text()),
    )
    mapping = (DATA / "verify_1000.yaml").read_text()
    # The 40 update targets and the 10 records the "Verify Dup" rows duplicate, in the index.
    targets = sorted(set(expected["updates"].values()))
    documents = [thing(uri, f"Verify Old {n:02d}", types=[]) for n, uri in enumerate(targets)]
    duplicated = [thing(new_uri(), f"Verify Dup {n:02d} {tag}", types=[]) for n in range(10)]
    await bulk_load(db_engine, documents + duplicated)
    async with AsyncSession(db_engine) as session:
        for document in duplicated:
            session.add(
                EntityLabel(
                    uri=document["id"],
                    type="HumanMadeObject",
                    labels={"en": document["_label"]},
                    default_label=document["_label"],
                )
            )
        await session.commit()
    await index_all(client, documents + duplicated)
    before = {id_of(document["id"]): document for document in documents}
    async with AsyncSession(db_engine) as session:
        stored = {
            record.id: canonical_json(record.data)
            for record in await session.scalars(select(Record).where(Record.id.in_(before)))
        }
    assert await named(client, "Verify Old") == 40

    started = time.perf_counter()
    view = await staged_import(curated, editor, content, fmt="csv", mapping=mapping)
    timing("stage 1,000 rows", time.perf_counter() - started)

    batch_id = view["id"]
    summary = view["import_summary"]
    assert summary["items"] == 1000
    cell_rows = sum(1 for code in expected["bad"].values() if code == errors.ITEM_CELL)
    # an unplaceable cell keeps the row's kind (create) but keeps it from being written
    assert summary["by_kind"] == {
        "create": 950 + cell_rows,
        "update": 40,
        "invalid": 10 - cell_rows,
    }
    items = await import_items(curated, editor, batch_id)
    for seq, code in expected["bad"].items():
        item = items[int(seq)]
        assert item["kind"] == ("create" if code == errors.ITEM_CELL else "invalid"), seq
        assert code in [d["code"] for d in item["diagnostics"]], (seq, item["diagnostics"])
    with_candidates = [item["seq"] for item in items if item["candidates"]]
    assert with_candidates == expected["duplicates"]
    assert {items[seq]["decision"] for seq in with_candidates} == {"skip"}
    decided = await decide(
        curated, editor, batch_id, *[{"seq": seq, "decision": "create"} for seq in with_candidates]
    )
    assert decided.status_code == 200, decided.text

    started = time.perf_counter()
    response = await commit_with(
        curated, editor, batch_id, decided.json()["review_digest"], accept_warnings=True
    )
    timing("commit (990 records)", time.perf_counter() - started)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["chunks"] == 5 and result["status"] == "committed"
    assert len(result["written"]) == 990
    refused = {item["params"]["seq"]: item["code"] for item in result["refused"]}
    assert refused == {int(seq): errors.OUTCOME_INVALID for seq in expected["bad"]}
    items = await import_items(curated, editor, batch_id)
    created = [
        UUID(item["record_id"])
        for item in items
        if item["kind"] == "create" and item["commit_outcome"]["version_after"] == 1
    ]
    assert len(created) == 950
    for seq, uri in expected["updates"].items():
        assert items[int(seq)]["commit_outcome"]["version_after"] == 2, seq
        assert items[int(seq)]["record_id"] == str(id_of(uri))

    await sync(conn, client)
    assert await named(client, "Verify New") == 940
    assert await named(client, "Verify Dup") == 20  # the ten loaded and the ten created
    assert await named(client, "Verify Updated") == 40
    assert await named(client, "Verify Old") == 0
    assert await named(client, "Verify Bad") == 0

    reverted = await act(curated, editor, batch_id, "revert")
    assert reverted.status_code == 200, reverted.text
    undone = reverted.json()
    assert undone["left"] == [] and undone["status"] == "reverted"
    assert len(undone["restored"]) == 990
    async with AsyncSession(db_engine) as session:
        statuses = set(await session.scalars(select(Record.status).where(Record.id.in_(created))))
        for record in await session.scalars(select(Record).where(Record.id.in_(before))):
            assert record.version == 3
            assert canonical_json(record.data) == stored[record.id]
    assert statuses == {RecordStatus.DELETED}

    await sync(conn, client)
    assert await named(client, "Verify New") == 0
    assert await named(client, "Verify Dup") == 10
    assert await named(client, "Verify Updated") == 0
    assert await named(client, "Verify Old") == 40
