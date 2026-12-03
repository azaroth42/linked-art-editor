"""The Review Inbox's validation summaries (contract 2.9 §2.4, §3.3; tests 24-30).

``lae.collab.summary`` checks quiet drafts with publish's ``check_bundle`` against the real
in-process ``crdt-ws`` (``network``) and stores one row per draft, labelled with the state it
checked; ``GET /api/drafts`` shows a row only for the draft's current state. All tests share the
worker's database, so a run may also check other tests' drafts: assertions look at this test's
records only, and the ordering test uses drafts older than any other test makes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.collab import summary
from lae.crdt.client import CrdtWsClient
from lae.db.models import CrdtDraft, DraftValidation, DraftValidationStatus
from lae.publish import errors
from lae.settings import Settings
from tests.api.conftest import CRDT_WS_URL, INTERNAL_TOKEN
from tests.auth.conftest import Served
from tests.collab.conftest import publish_accepting
from tests.publish.conftest import (
    Caller,
    Network,
    caller,
    edit,
    new_draft,
    open_draft,
    painting,
    person,
    person_with_violation,
    person_with_warning,
    validate,
)
from tests.publish.test_publish import add_name

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def crdt(network: Network) -> AsyncIterator[CrdtWsClient]:
    """The scheduler's ``crdt-ws`` client, reaching the in-process ``crdt-ws``."""
    async with httpx.AsyncClient(transport=network) as http:
        yield CrdtWsClient(http, CRDT_WS_URL, INTERNAL_TOKEN)


def settings_of(served: Served) -> Settings:
    settings: Settings = served.app.state.settings
    return settings


async def draft_state(engine: AsyncEngine, record_id: UUID) -> tuple[int, int]:
    """``(draft_epoch, last_update_id)`` of the record's draft row."""
    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                select(CrdtDraft.draft_epoch, CrdtDraft.last_update_id).where(
                    CrdtDraft.record_id == record_id
                )
            )
        ).one()
    return int(row[0]), int(row[1])


async def stored_summary(engine: AsyncEngine, record_id: UUID) -> DraftValidation | None:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return await session.get(DraftValidation, record_id)


async def check(
    sessions: Sessions, crdt: CrdtWsClient, served: Served, engine: AsyncEngine, record_id: UUID
) -> bool:
    """Refresh one draft's summary, whatever the rest of the database holds."""
    epoch, update_id = await draft_state(engine, record_id)
    return await summary.refresh_one(
        sessions, crdt, settings_of(served), summary._Due(record_id, epoch, update_id)
    )


async def run(sessions: Sessions, crdt: CrdtWsClient, served: Served, **options: Any) -> Any:
    """One run with no quiet period (unless given)."""
    options.setdefault("limit", 1000)
    options.setdefault("quiet", timedelta(0))
    return await summary.refresh(sessions, crdt, settings_of(served), **options)


async def inbox(served: Served, who: Caller, query: str = "") -> dict[str, Any]:
    """``GET /api/drafts`` as ``{record_id: entry}``."""
    response = await served.client.get(f"/api/drafts{query}", headers=who.headers)
    assert response.status_code == 200, response.text
    return {entry["record_id"]: entry for entry in response.json()}


# -- 24 ---------------------------------------------------------------------------------------


async def clean(served: Served, network: Network, editor: Caller) -> UUID:
    record_id, _ = await new_draft(served, editor, "Person", person())
    return record_id


async def warning(served: Served, network: Network, editor: Caller) -> UUID:
    record_id, _ = await new_draft(served, editor, "Person", person_with_warning())
    return record_id


async def violation_in_a_stub(served: Served, network: Network, editor: Caller) -> UUID:
    _, maker_uri = await new_draft(served, editor, "Person", person_with_violation())
    record_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    return record_id


async def stub_without_a_draft(served: Served, network: Network, editor: Caller) -> UUID:
    maker_id, maker_uri = await new_draft(served, editor, "Person", person())
    record_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    await network.rooms.close(maker_id, discard=True)
    return record_id


Scenario = Callable[[Served, Network, Caller], Awaitable[UUID]]


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        (clean, DraftValidationStatus.OK),
        (warning, DraftValidationStatus.WARNINGS),
        (violation_in_a_stub, DraftValidationStatus.VIOLATIONS),
        (stub_without_a_draft, DraftValidationStatus.BLOCKED),
    ],
    ids=lambda value: getattr(value, "__name__", str(value)),
)
async def test_the_summary_matches_validate(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
    scenario: Scenario,
    expected: DraftValidationStatus,
) -> None:
    editor = await caller(db_engine)
    record_id = await scenario(served, network, editor)
    validated = await validate(served, editor, record_id)

    assert await check(sessions, crdt, served, db_engine, record_id)
    row = await stored_summary(db_engine, record_id)
    assert row is not None and row.status is expected
    assert (row.draft_epoch, row.last_update_id) == await draft_state(db_engine, record_id)
    if expected is DraftValidationStatus.BLOCKED:
        assert (validated.status_code, validated.json()["code"]) == (409, errors.NO_DRAFT)
        assert (row.code, row.violations, row.warnings) == (errors.NO_DRAFT, 0, 0)
        return
    assert validated.status_code == 200, validated.text
    body = validated.json()
    items = body["items"] + [item for found in body["stubs"].values() for item in found["items"]]
    assert row.code is None
    assert row.violations == sum(1 for item in items if item["severity"] == "violation")
    assert row.warnings == sum(1 for item in items if item["severity"] == "warning")
    assert (row.violations > 0) == (expected is DraftValidationStatus.VIOLATIONS)
    entry = (await inbox(served, editor))[str(record_id)]
    assert entry["validation"]["status"] == expected.value


# -- 25 ---------------------------------------------------------------------------------------


async def test_an_edit_makes_the_summary_unchecked_until_the_next_run(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
) -> None:
    editor = await caller(db_engine)
    record_id = await clean(served, network, editor)
    key = str(record_id)
    await run(sessions, crdt, served)
    assert (await inbox(served, editor))[key]["validation"]["status"] == "ok"
    assert key in await inbox(served, editor, "?validation=ok")

    await edit(network, record_id, editor.id, add_name("Another name"))

    assert (await inbox(served, editor))[key]["validation"] is None
    assert key not in await inbox(served, editor, "?validation=ok")
    assert key in await inbox(served, editor, "?validation=unchecked")
    await run(sessions, crdt, served, quiet=timedelta(hours=1))  # not quiet long enough
    assert (await inbox(served, editor))[key]["validation"] is None

    await run(sessions, crdt, served)
    current = (await inbox(served, editor))[key]["validation"]
    assert current is not None and current["status"] == "ok"
    assert key in await inbox(served, editor, "?validation=ok")
    assert key not in await inbox(served, editor, "?validation=unchecked")


# -- 26 ---------------------------------------------------------------------------------------


async def test_a_check_overtaken_by_an_edit_is_never_shown_as_current(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = await caller(db_engine)
    record_id = await clean(served, network, editor)
    checked_state = await draft_state(db_engine, record_id)
    real = summary.check_bundle
    parked, release = asyncio.Event(), asyncio.Event()

    async def parking(*args: Any, **kwargs: Any) -> Any:
        checked = await real(*args, **kwargs)
        parked.set()
        await release.wait()
        return checked

    monkeypatch.setattr(summary, "check_bundle", parking)
    task = asyncio.create_task(check(sessions, crdt, served, db_engine, record_id))
    try:
        await asyncio.wait_for(parked.wait(), 15)
        await edit(network, record_id, editor.id, add_name("While checking"))
    finally:
        release.set()
    assert await asyncio.wait_for(task, 15)

    row = await stored_summary(db_engine, record_id)
    assert row is not None and (row.draft_epoch, row.last_update_id) == checked_state
    assert await draft_state(db_engine, record_id) != checked_state
    assert (await inbox(served, editor))[str(record_id)]["validation"] is None


# -- 27 ---------------------------------------------------------------------------------------


async def test_an_older_check_never_replaces_a_newer_summary(
    served: Served, network: Network, db_engine: AsyncEngine, sessions: Sessions
) -> None:
    editor = await caller(db_engine)
    record_id = await clean(served, network, editor)
    newer = summary._Summary(DraftValidationStatus.WARNINGS, warnings=2)
    older = summary._Summary(DraftValidationStatus.OK)
    await summary.store_summary(sessions, record_id, 3, 7, newer)

    await summary.store_summary(sessions, record_id, 3, 6, older)  # an older update
    await summary.store_summary(sessions, record_id, 2, 9, older)  # an older epoch
    row = await stored_summary(db_engine, record_id)
    assert row is not None
    assert (row.draft_epoch, row.last_update_id, row.status, row.warnings) == (
        3,
        7,
        DraftValidationStatus.WARNINGS,
        2,
    )

    await summary.store_summary(sessions, record_id, 3, 7, older)  # the same state: replaced
    await summary.store_summary(sessions, record_id, 4, 0, newer)  # a later epoch: replaced
    row = await stored_summary(db_engine, record_id)
    assert row is not None and (row.draft_epoch, row.last_update_id) == (4, 0)


# -- 28 ---------------------------------------------------------------------------------------


async def age_draft(engine: AsyncEngine, record_id: UUID, days: float) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE crdt_drafts SET last_activity_at = now() - make_interval(secs => :s) "
                "WHERE record_id = :id"
            ),
            {"s": days * 86400, "id": record_id},
        )


async def test_quiet_period_batch_limit_and_order(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
) -> None:
    editor = await caller(db_engine)
    # Older than any draft another test leaves behind: the oldest of the whole database.
    oldest, older, old, active, checked_long_ago = [
        await clean(served, network, editor) for _ in range(5)
    ]
    for record_id, days in ((oldest, 1000), (older, 999), (old, 998), (checked_long_ago, 2000)):
        await age_draft(db_engine, record_id, days)
    assert await check(sessions, crdt, served, db_engine, checked_long_ago)
    async with AsyncSession(db_engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE draft_validations SET checked_at = now() - interval '25 hours' "
                "WHERE record_id = :id"
            ),
            {"id": checked_long_ago},
        )
    max_age = timedelta(hours=settings_of(served).draft_validation_max_age_hours)

    due = await summary._due(sessions, limit=10_000, quiet=timedelta(seconds=30), max_age=max_age)
    mine = [
        item.record_id
        for item in due
        if item.record_id in {oldest, older, old, active, checked_long_ago}
    ]
    # The stale ones first, oldest first; then the summaries past MAX_AGE; never the active one.
    assert mine == [oldest, older, old, checked_long_ago]

    result = await run(sessions, crdt, served, limit=2, quiet=timedelta(seconds=30))
    assert result.checked == 2
    assert await stored_summary(db_engine, oldest) is not None
    assert await stored_summary(db_engine, older) is not None
    assert await stored_summary(db_engine, old) is None
    assert await stored_summary(db_engine, active) is None


# -- 29 ---------------------------------------------------------------------------------------


async def draft_rows(engine: AsyncEngine, record_ids: list[UUID]) -> list[Any]:
    async with AsyncSession(engine) as session:
        return list(
            (
                await session.execute(
                    text(
                        "SELECT row_to_json(crdt_drafts)::text FROM crdt_drafts "
                        "WHERE record_id = ANY(:ids) ORDER BY record_id"
                    ),
                    {"ids": record_ids},
                )
            ).scalars()
        )


async def test_the_refresher_changes_no_draft(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = await caller(db_engine)
    ids = [await clean(served, network, editor), await violation_in_a_stub(served, network, editor)]
    before = await draft_rows(db_engine, ids)
    parked, release = asyncio.Event(), asyncio.Event()
    pids: list[int] = []

    async def parking(session: AsyncSession) -> None:
        if not parked.is_set():
            pids.append(int(await session.scalar(select(func.pg_backend_pid())) or 0))
            parked.set()
            await release.wait()

    monkeypatch.setattr(summary, "_stored", parking)
    task = asyncio.create_task(check(sessions, crdt, served, db_engine, ids[0]))
    try:
        await asyncio.wait_for(parked.wait(), 15)
        async with AsyncSession(db_engine) as session:
            locked = (
                await session.execute(
                    text(
                        "SELECT c.relname, l.mode FROM pg_locks l "
                        "JOIN pg_class c ON c.oid = l.relation WHERE l.pid = :pid"
                    ),
                    {"pid": pids[0]},
                )
            ).all()
    finally:
        release.set()
    assert await asyncio.wait_for(task, 15)
    relations = {name for name, _ in locked}
    assert "draft_validations" in relations
    assert not relations & {"records", "crdt_drafts", "crdt_updates"}

    await run(sessions, crdt, served)
    assert await draft_rows(db_engine, ids) == before


# -- 30 ---------------------------------------------------------------------------------------


async def test_orphaned_summaries_are_pruned(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
) -> None:
    editor = await caller(db_engine)
    published, discarded, kept = [await clean(served, network, editor) for _ in range(3)]
    for record_id in (published, discarded, kept):
        assert await check(sessions, crdt, served, db_engine, record_id)

    assert (await publish_accepting(served, editor, published)).status_code == 200
    response = await served.client.post(
        f"/api/records/{discarded}/draft/discard", headers=editor.headers
    )
    assert response.status_code in (200, 204), response.text

    assert await summary.prune(sessions) >= 2
    assert await stored_summary(db_engine, published) is None
    assert await stored_summary(db_engine, discarded) is None
    assert await stored_summary(db_engine, kept) is not None


# -- review: the join also needs the epoch ----------------------------------------------------


async def test_a_summary_of_an_earlier_epoch_is_never_shown_for_the_next_draft(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    sessions: Sessions,
    crdt: CrdtWsClient,
) -> None:
    """A new draft starts at ``last_update_id = 0`` like the one before it: only the epoch
    tells their summaries apart until the old one is pruned (contract §3.3 item 14)."""
    editor = await caller(db_engine)
    record_id = await clean(served, network, editor)
    assert await check(sessions, crdt, served, db_engine, record_id)
    first = await draft_state(db_engine, record_id)
    assert (await inbox(served, editor))[str(record_id)]["validation"]["status"] == "ok"

    assert (await publish_accepting(served, editor, record_id)).status_code == 200
    await open_draft(network, record_id)  # the next epoch, nothing written yet; not pruned

    second = await draft_state(db_engine, record_id)
    assert second[0] > first[0] and second[1] == first[1] == 0
    row = await stored_summary(db_engine, record_id)
    assert row is not None and row.draft_epoch == first[0]
    assert (await inbox(served, editor))[str(record_id)]["validation"] is None
    assert str(record_id) in await inbox(served, editor, "?validation=unchecked")
    assert str(record_id) not in await inbox(served, editor, "?validation=ok")
