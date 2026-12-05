"""The batch import routes (Step 2.15; contract 2.15 §2.5, §3.10, §5 tests 42-43)."""

from __future__ import annotations

import csv
import io
from typing import Any
from uuid import UUID

import httpx
import orjson
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch import errors
from lae.batch.importing import CSV_COLUMNS, Entry, diagnostics_csv
from lae.db.models import (
    EditBatch,
    EditBatchItem,
    EditBatchItemDecision,
    EditBatchItemKind,
    Record,
)
from lae.ops.errors import MAINTENANCE
from tests.batch.conftest import (
    PAINTING,
    SCULPTURE,
    batch_view,
    bulk_load,
    commit_with,
    decide,
    jsonl,
    new_uri,
    person_doc,
    stage,
    staged_import,
    thing,
    upload,
)
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    curated_fixture,
    editor,
    fresh_index_fixture,
    index_fixture,
)
from tests.ops.support import reset_settings, set_setting
from tests.publish.conftest import Caller, caller

pytestmark = pytest.mark.usefixtures("fresh_index")

TITLES = "class: HumanMadeObject\ncolumns:\n  Title: title\n"
FORMULAS = ['=HYPERLINK("http://evil.example")', "+1", "-2", "@SUM(A1)", "\tx", "\rx", "＝1"]
"""Values a spreadsheet could read as a formula (OWASP), with a full-width ``=``."""


async def stored_counts(engine: AsyncEngine) -> tuple[int, int]:
    async with AsyncSession(engine) as session:
        batches = await session.scalar(select(func.count()).select_from(EditBatch))
        items = await session.scalar(select(func.count()).select_from(EditBatchItem))
    return int(batches or 0), int(items or 0)


def code_of(response: httpx.Response) -> tuple[int, str | None]:
    body = response.json()
    return response.status_code, body.get("code") if isinstance(body, dict) else None


async def inspect(app: Curated, who: Caller, content: bytes) -> httpx.Response:
    return await app.client.post(
        "/api/batches/import/inspect",
        files={"file": ("items.csv", content, "text/csv")},
        headers=who.headers,
    )


async def routes(
    app: Curated, who: Caller, batch_id: str, csv_content: bytes, digest: str | None
) -> dict[str, httpx.Response]:
    """Every import route of §2.5, called by ``who`` on ``batch_id``."""
    headers = who.headers
    base = f"/api/batches/{batch_id}"
    return {
        "import": await upload(app, who, jsonl(person_doc(f"Routes {new_uri()[-12:]}"))),
        "inspect": await inspect(app, who, csv_content),
        "read": await app.client.get(base, headers=headers),
        "items": await app.client.get(f"{base}/items", headers=headers),
        "csv": await app.client.get(f"{base}/diagnostics.csv", headers=headers),
        "decisions": await decide(app, who, batch_id, {"seq": 0, "decision": "skip"}),
        "commit": await commit_with(app, who, batch_id, digest),
        "revert": await app.client.post(f"{base}/revert", headers=headers),
    }


# -- 42 -----------------------------------------------------------------------------------------


async def test_import_endpoints_permissions_and_shapes(
    curated: Curated,
    editor: Caller,  # noqa: F811
    db_engine: AsyncEngine,
) -> None:
    csv_content = ("Title,Note\n" + "".join(f"Row {n},Note {n}\n" for n in range(7))).encode()
    view = await staged_import(
        curated,
        editor,
        jsonl(person_doc("Shape Anna 42"), person_doc("Shape Bert 42")),
    )
    batch_id = view["id"]
    assert view["kind"] == "import" and view["status"] == "staged"
    assert view["operation"] is None and isinstance(view["review_digest"], str)
    assert view["import_summary"]["items"] == 2

    for role in ("Viewer", "Collaborator"):
        who = await caller(db_engine, role)
        before = await stored_counts(db_engine)
        answers = await routes(curated, who, batch_id, csv_content, view["review_digest"])
        for name in ("import", "inspect", "decisions", "commit", "revert"):
            assert code_of(answers[name]) == (403, "LAE-AUTH-001"), (role, name)
        for name in ("read", "items", "csv"):
            assert answers[name].status_code == 200, (role, name)
        assert await stored_counts(db_engine) == before, role
    for path in ("", "/items", "/diagnostics.csv"):
        anonymous = await curated.client.get(f"/api/batches/{batch_id}{path}")
        assert anonymous.status_code == 401, path

    # inspect: the header and the first five data rows; nothing stored
    before = await stored_counts(db_engine)
    inspected = await inspect(curated, editor, csv_content)
    assert inspected.status_code == 200, inspected.text
    assert inspected.json() == {
        "headers": ["Title", "Note"],
        "rows": [[f"Row {n}", f"Note {n}"] for n in range(5)],
    }
    assert await stored_counts(db_engine) == before

    # the Editor's answers and their shapes
    items = await curated.client.get(
        f"/api/batches/{batch_id}/items", params={"limit": 1}, headers=editor.headers
    )
    assert items.status_code == 200
    page = items.json()
    assert page["total"] == 2 and [item["seq"] for item in page["items"]] == [0]
    assert set(page["items"][0]) >= {
        "seq",
        "source",
        "kind",
        "record_id",
        "record",
        "diagnostics",
        "candidates",
        "duplicate_of",
        "decision",
        "unit",
        "commit_outcome",
        "revert_outcome",
    }
    too_many = await curated.client.get(
        f"/api/batches/{batch_id}/items", params={"limit": 10_000}, headers=editor.headers
    )
    assert too_many.status_code == 422
    exported = await curated.client.get(
        f"/api/batches/{batch_id}/diagnostics.csv", headers=editor.headers
    )
    assert exported.headers["content-type"] == "text/csv; charset=utf-8"
    assert exported.headers["content-disposition"] == (
        f'attachment; filename="import-{batch_id}.csv"'
    )
    assert next(csv.reader(io.StringIO(exported.text))) == list(CSV_COLUMNS)
    decided = await decide(curated, editor, batch_id, {"seq": 1, "decision": "skip"})
    assert decided.status_code == 200, decided.text
    assert decided.json()["review_digest"] != view["review_digest"]
    stale = await commit_with(curated, editor, batch_id, view["review_digest"])
    assert code_of(stale) == (409, errors.IMPORT_DIGEST_STALE)
    no_digest = await curated.client.post(f"/api/batches/{batch_id}/commit", headers=editor.headers)
    assert code_of(no_digest) == (428, errors.IMPORT_DIGEST_MISSING)
    committed = await commit_with(curated, editor, batch_id, decided.json()["review_digest"])
    assert committed.status_code == 200, committed.text
    assert set(committed.json()) >= {"batch_id", "status", "written", "refused", "chunks"}
    late = await decide(curated, editor, batch_id, {"seq": 1, "decision": "create"})
    assert code_of(late) == (409, "LAE-BATCH-002")
    undone = await curated.client.post(f"/api/batches/{batch_id}/revert", headers=editor.headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["status"] == "reverted"
    assert (await batch_view(curated, editor, batch_id))["status"] == "reverted"

    # the import routes on a batch of another kind
    (record_id,) = await bulk_load(db_engine, [thing(new_uri(), "Other kind", types=[PAINTING])])
    other = await stage(
        curated,
        editor,
        {
            "selector": {"ids": [str(record_id)]},
            "path": "classified_as",
            "old_uri": PAINTING,
            "new_uri": SCULPTURE,
        },
    )
    assert other.status_code == 201, other.text
    other_id = other.json()["id"]
    for answer in (
        await curated.client.get(f"/api/batches/{other_id}/items", headers=editor.headers),
        await decide(curated, editor, other_id, {"seq": 0, "decision": "skip"}),
        await curated.client.get(
            f"/api/batches/{other_id}/diagnostics.csv", headers=editor.headers
        ),
    ):
        assert code_of(answer) == (422, "LAE-BATCH-004")
        assert answer.json()["params"]["reason"] == "kind"
    unknown = await curated.client.get(f"/api/batches/{UUID(int=1)}/items", headers=editor.headers)
    assert code_of(unknown) == (404, "LAE-BATCH-001")


# -- 43 -----------------------------------------------------------------------------------------


def orjson_dumps(value: Any) -> str:
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS).decode()


def unneutralized(field: str) -> str:
    """The value a neutralized field stands for (``'`` dropped before a formula start)."""
    if field.startswith("'") and len(field) > 1 and field[1] in "=+-@\t\r\n＝＋－＠":
        return field[1:]
    return field


def assert_no_formula(rows: list[list[str]]) -> None:
    for row in rows:
        for field in row:
            assert not field or field[0] not in "=+-@\t\r\n＝＋－＠", row


async def test_diagnostics_csv_cannot_carry_formulas(
    curated: Curated,
    editor: Caller,  # noqa: F811
    db_engine: AsyncEngine,
) -> None:
    # Through the route: the item's source is the uploaded file's name.
    for value in ("=HYPERLINK(1)", "+1", "-2", "@SUM(A1)", "＝1"):
        response = await upload(
            curated, editor, b"not json\n", name=f"{value}.jsonl"
        )  # an invalid item: one diagnostic row
        assert response.status_code == 201, response.text
        batch_id = response.json()["id"]
        exported = await curated.client.get(
            f"/api/batches/{batch_id}/diagnostics.csv", headers=editor.headers
        )
        rows = list(csv.reader(io.StringIO(exported.text)))[1:]
        assert rows and all(row[1] == f"'{value}.jsonl:1" for row in rows)
        assert_no_formula(rows)

    # Every field of every kind of row, from entries whose values begin with each start.
    entries: list[Entry] = []
    for seq, value in enumerate(FORMULAS):
        entries.append(
            Entry(
                seq=seq,
                source=value,
                kind=EditBatchItemKind.CREATE,
                record_id=UUID(int=seq + 1),
                version_before=0,
                source_uri=None,
                diagnostics=[
                    {
                        "severity": value,
                        "code": value,
                        "path": value,
                        "params": {"value": value},
                    }
                ],
                candidates=[],
                duplicate_of=value,
                decision=EditBatchItemDecision.LINK,
                commit_outcome={"code": value, "params": {"value": value}, "version_after": None},
                revert_outcome={"code": value, "params": {}, "version_after": None},
            )
        )

    text = diagnostics_csv(entries)

    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert rows[0] == list(CSV_COLUMNS)
    body = rows[1:]
    assert len(body) == 3 * len(FORMULAS)
    assert_no_formula(body)
    for seq, value in enumerate(FORMULAS):
        diagnostic, commit_row, revert_row = body[3 * seq : 3 * seq + 3]
        assert diagnostic[1] == diagnostic[5] == diagnostic[6] == diagnostic[7] == "'" + value
        assert diagnostic[8] == "'" + value
        assert [unneutralized(field) for field in diagnostic] == [
            str(seq),
            value,
            "create",
            str(UUID(int=seq + 1)),
            "link",
            value,
            value,
            value,
            value,
            orjson_dumps({"value": value}),
            "",
        ]
        assert commit_row[-1] == "'" + value and unneutralized(commit_row[-1]) == value
        assert revert_row[-1] == "revert:" + value  # does not begin with a formula start
        assert unneutralized(commit_row[9]) == orjson_dumps({"value": value})


# -- review of #267: the maintenance gate (Step 2.17, ADR-0058) ------------------------------------


async def test_maintenance_refuses_an_imports_commit_and_revert_before_any_work(
    curated: Curated,
    editor: Caller,  # noqa: F811
    db_engine: AsyncEngine,
) -> None:
    """An import's commit creates records and its revert tombstones them: both are record
    writes behind the gate, like every batch's. Staging and decisions write no record."""

    async def records() -> int:
        async with AsyncSession(db_engine) as session:
            return int(await session.scalar(select(func.count()).select_from(Record)) or 0)

    view = await staged_import(curated, editor, jsonl(person_doc("Gated Anna")))
    batch_id, digest = view["id"], view["review_digest"]
    before = await records()
    try:
        await set_setting(db_engine, "maintenance_mode", True)

        refused = await commit_with(curated, editor, batch_id, digest)
        assert code_of(refused) == (503, MAINTENANCE)
        assert refused.headers["retry-after"] == "60"
        assert await records() == before
        # Not even the digest was pinned: decisions are still open, and they write no record.
        staged = await batch_view(curated, editor, batch_id)
        assert (staged["status"], staged["review_digest"]) == ("staged", digest)
        decided = await decide(curated, editor, batch_id, {"seq": 0, "decision": "create"})
        assert decided.status_code == 200
        again = await staged_import(curated, editor, jsonl(person_doc("Gated Bert")))
        assert again["status"] == "staged" and await records() == before

        await set_setting(db_engine, "maintenance_mode", False)
        committed = await commit_with(curated, editor, batch_id, digest)
        assert committed.status_code == 200 and len(committed.json()["written"]) == 1
        assert await records() == before + 1

        await set_setting(db_engine, "maintenance_mode", True)
        revert = await curated.client.post(
            f"/api/batches/{batch_id}/revert", headers=editor.headers
        )
        assert code_of(revert) == (503, MAINTENANCE)
        after = await batch_view(curated, editor, batch_id)
        assert after["status"] == "committed"
    finally:
        await reset_settings(db_engine)
