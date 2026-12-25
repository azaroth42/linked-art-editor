"""Publish under concurrency and failure (Step 1.10): the integrity boundary.

Three things must hold whatever the timing:

- two publishes of one draft produce exactly one version;
- a publish that races an edit either contains the edit or fails without writing anything, and
  the edit is never silently dropped;
- a failure anywhere before the commit leaves every table, and the draft, as they were.

The interleavings are forced, not hoped for: a test holds a row lock, or parks the publish at a
known point, and looks at ``pg_stat_activity`` until the other side is really waiting.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.records import new_record_data
from lae.crdt import store
from lae.crdt.rooms import DraftSupersededError, Room
from lae.db.models import QaFindingStatus, Record
from lae.labels import upsert
from lae.projection import ops
from lae.publish import errors, service
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.api.conftest import insert_record, new_uri, titled_record
from tests.crdt.helpers import crash, eventually
from tests.curation.conftest import (  # noqa: F401  (fixtures "curated", "index", "fresh_index")
    Curated,
    IndexClient,
    curated_fixture,
    delete,
    fresh_index_fixture,
    index_fixture,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    Network,
    Served,
    Stored,
    add_finding,
    caller,
    edit,
    new_draft,
    open_draft,
    painting,
    person,
    publish,
    stored,
    validate,
    validated_states,
)
from tests.sync.conftest import held_by

WAITING_FOR_A_LOCK = text(
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def names(document: dict[str, Any]) -> list[str]:
    return [name["content"] for name in document["identified_by"]]


async def lock_waiters(engine: AsyncEngine) -> int:
    """Number of backends of the test database that are waiting for a lock."""
    async with AsyncSession(engine) as session:
        return int(await session.scalar(WAITING_FOR_A_LOCK) or 0)


def waiting(engine: AsyncEngine, count: int) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return await lock_waiters(engine) >= count

    return check


def fingerprint(state: Stored) -> tuple[Any, ...]:
    """Everything a failed publish must leave unchanged."""
    record = state.record
    assert record is not None
    draft = state.draft
    label = state.label
    return (
        state.counts,
        record.version,
        record.draft_epoch,
        record.etag,
        record.data,
        record.updated_at,
        None if draft is None else (draft.draft_epoch, draft.last_update_id, bytes(draft.state)),
        None
        if label is None
        else (label.type, label.labels, label.default_label, label.metatype_uris, label.updated_at),
        [
            (finding.code, finding.status, finding.resolved_by, finding.updated_at)
            for finding in state.findings
        ],
    )


def outcome(response: httpx.Response) -> tuple[int, str | None]:
    return response.status_code, response.json().get("code")


# -- double publish -----------------------------------------------------------------------------


async def test_two_publishes_of_one_draft_make_exactly_one_version(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """Both validate the same snapshot and reach the row lock; one commits, the other is told."""
    editor = await caller(db_engine)
    second_editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    await edit(network, record_id, editor.id, add_name("Second name"))

    async with db_engine.connect() as blocker:
        await blocker.execute(select(Record.id).where(Record.id == record_id).with_for_update())
        racing = [
            asyncio.create_task(publish(served, who, record_id, summary=summary))
            for who, summary in ((editor, "one"), (second_editor, "two"))
        ]
        await eventually(waiting(db_engine, 2), what="both publishes wait for the row lock")
        await blocker.rollback()
    responses = await asyncio.gather(*racing)

    assert sorted(outcome(response) for response in responses) == [
        (200, None),
        (409, errors.DRAFT_CHANGED),
    ]
    lost = next(response for response in responses if response.status_code == 409)
    assert lost.json()["params"] == {"id": str(record_id)}
    after = await stored(db_engine, record_id)
    assert after.counts == (1, 1, 1, 0, 0)
    assert after.record is not None
    assert (after.record.version, after.record.draft_epoch) == (1, 1)
    assert names(after.record.data) == ["Ada Lovelace", "Second name"]


async def test_many_simultaneous_publishes_make_exactly_one_version(
    served: Served, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())

    responses = await asyncio.gather(*(publish(served, editor, record_id) for _ in range(8)))

    outcomes = [outcome(response) for response in responses]
    assert outcomes.count((200, None)) == 1, outcomes
    # A loser either lost the row lock or arrived after the draft was gone.
    assert all(
        result in ((200, None), (409, errors.DRAFT_CHANGED), (409, errors.NO_DRAFT))
        for result in outcomes
    ), outcomes
    after = await stored(db_engine, record_id)
    assert after.counts == (1, 1, 1, 0, 0)
    assert after.record is not None and after.record.version == 1


async def test_bundles_that_share_stubs_lock_them_in_one_order(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """Two bundles reach the same two stubs from opposite ends and must not deadlock.

    The stubs refer to each other, so one publish discovers them as (first, second) and the
    other as (second, first). Locked in discovery order, each publish would hold one stub and
    wait for the other; locked in UUID order, both queue for the same row.
    """
    editor = await caller(db_engine)
    first_id, first_uri = await new_draft(served, editor, "Group", person("First workshop"))
    second_id, second_uri = await new_draft(
        served,
        editor,
        "Group",
        {**person("Second workshop"), "member_of": [{"id": first_uri, "type": "Group"}]},
    )
    await network.rooms.close(first_id, discard=True)
    await network.rooms.open(
        first_id,
        content=new_record_data(
            "Group",
            first_uri,
            1,
            {**person("First workshop"), "member_of": [{"id": second_uri, "type": "Group"}]},
            label_language="en",
            known=NOTHING_KNOWN,
        ),
    )
    one_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("One", first_uri))
    two_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Two", second_uri))
    stubs = sorted([first_id, second_id])

    async with db_engine.connect() as blocker:
        await blocker.execute(select(Record.id).where(Record.id.in_(stubs)).with_for_update())
        racing = [
            asyncio.create_task(publish(served, editor, object_id, NO_PRIMARY_NAME))
            for object_id in (one_id, two_id)
        ]
        await eventually(waiting(db_engine, 2), what="both publishes wait for a stub")
        await blocker.rollback()
    responses = await asyncio.wait_for(asyncio.gather(*racing), timeout=20)

    assert sorted(outcome(response) for response in responses) == [
        (200, None),
        (409, errors.DRAFT_CHANGED),
    ]
    for object_id, response in zip((one_id, two_id), responses, strict=True):
        if response.status_code == 200:
            assert response.json()["published"] == [str(object_id), *map(str, stubs)]
        else:
            # The first stub in lock order is where the loser finds its snapshot outdated.
            assert response.json()["params"] == {"id": str(stubs[0])}
            assert (await stored(db_engine, object_id)).counts == (0, 0, 0, 1, 0)
            # The stubs are published now; the retry is an ordinary publish of one record.
            retry = await publish(served, editor, object_id, NO_PRIMARY_NAME)
            assert retry.json()["published"] == [str(object_id)]
        assert (await stored(db_engine, object_id)).counts == (1, 1, 1, 0, 0)
    for stub_id in stubs:
        stub = await stored(db_engine, stub_id)
        assert stub.counts == (1, 1, 1, 0, 0)
        assert stub.record is not None and stub.record.version == 1


# -- a publish racing an edit -------------------------------------------------------------------


def edit_after_validation(
    monkeypatch: pytest.MonkeyPatch, network: Network, record_id: UUID, who: Caller, content: str
) -> None:
    """Make the next publish see one more edit of ``record_id`` right after it has validated."""
    validate = service._validate

    async def validate_then_edit(*args: Any, **kwargs: Any) -> None:
        await validate(*args, **kwargs)
        await edit(network, record_id, who.id, add_name(content))

    monkeypatch.setattr(service, "_validate", validate_then_edit)


async def test_an_edit_after_the_snapshot_fails_the_publish_and_stays_in_the_draft(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    typist = await caller(db_engine, "Collaborator")
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))

    states = await validated_states(served, editor, record_id)  # before the hook is armed
    with monkeypatch.context() as patched:
        edit_after_validation(patched, network, record_id, typist, "Typed during the publish")
        response = await publish(served, editor, record_id, draft_states=states)

    assert outcome(response) == (409, errors.DRAFT_CHANGED)
    assert response.json()["params"] == {"id": str(record_id)}
    after = await stored(db_engine, record_id)
    assert after.counts == (0, 0, 0, 1, 1)
    assert after.record is not None
    assert (after.record.version, after.record.draft_epoch) == (0, 0)
    room = await network.rooms.get(record_id)
    assert room is not None and room.draft_epoch == 0  # nobody was disconnected
    assert names((await network.rooms.snapshot(record_id)).jsonld) == [
        "Ada",
        "Typed during the publish",
    ]

    # Published again, the edit is part of the version, credited to who made it.
    assert (await publish(served, editor, record_id)).status_code == 200
    final = await stored(db_engine, record_id)
    assert final.record is not None
    assert names(final.record.data) == ["Ada", "Typed during the publish"]
    assert final.revision(1).authors == sorted([editor.id, typist.id])


async def test_an_edit_of_a_bundled_stub_fails_the_publish_of_the_whole_bundle(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    maker_id, maker_uri = await new_draft(served, editor, "Person", person("Ada"))
    object_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))

    states = await validated_states(served, editor, object_id)  # before the hook is armed
    with monkeypatch.context() as patched:
        edit_after_validation(patched, network, maker_id, editor, "Typed during the publish")
        response = await publish(served, editor, object_id, NO_PRIMARY_NAME, draft_states=states)

    assert outcome(response) == (409, errors.DRAFT_CHANGED)
    assert response.json()["params"] == {"id": str(maker_id)}
    assert (await stored(db_engine, object_id)).counts == (0, 0, 0, 1, 0)
    assert (await stored(db_engine, maker_id)).counts == (0, 0, 0, 1, 1)
    assert names((await network.rooms.snapshot(maker_id)).jsonld) == [
        "Ada",
        "Typed during the publish",
    ]


# -- the validated state and the locks (issue #214, contract 1.10b item 9) ------------------------


async def test_an_edit_after_the_state_was_compared_and_before_the_locks_refuses_the_publish(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second link: an edit the state comparison could not see is caught under the locks."""
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    states = await validated_states(served, editor, record_id)
    compared, release = asyncio.Event(), asyncio.Event()
    check = service._check_diagnostics

    def parked_check(*args: Any, **kwargs: Any) -> None:
        check(*args, **kwargs)
        compared.set()

    async def parked_write(*args: Any, **kwargs: Any) -> Any:
        await release.wait()
        return await write(*args, **kwargs)

    write = service._write_bundle
    monkeypatch.setattr(service, "_check_diagnostics", parked_check)
    monkeypatch.setattr(service, "_write_bundle", parked_write)
    publishing = asyncio.create_task(publish(served, editor, record_id, draft_states=states))
    await asyncio.wait_for(compared.wait(), 10)
    await edit(network, record_id, editor.id, add_name("Typed after the comparison"))
    assert (await stored(db_engine, record_id)).counts == (0, 0, 0, 1, 1)  # committed
    release.set()

    response = await asyncio.wait_for(publishing, 20)
    assert outcome(response) == (409, errors.DRAFT_CHANGED)
    assert response.json()["params"] == {"id": str(record_id)}
    after = await stored(db_engine, record_id)
    assert after.counts == (0, 0, 0, 1, 1)
    assert after.record is not None and after.record.version == 0
    assert names((await network.rooms.snapshot(record_id)).jsonld) == [
        "Ada",
        "Typed after the comparison",
    ]


async def test_a_check_taken_while_an_update_is_committed_but_not_yet_applied_cannot_publish(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first link: the state a snapshot carries names the content it carries.

    ``Room._write`` commits an update before it applies it. A check that reads the room in
    between sees the old content, and must be given the old ``last_update_id`` with it (never
    the committed one): a publish with that state is then refused, under the locks while the
    update is still unapplied, and by the comparison once it has been applied. Whatever the
    timing, the edit is published only after a check that saw it.
    """
    editor = await caller(db_engine)
    typist = await caller(db_engine, "Collaborator")
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    committed, apply = asyncio.Event(), asyncio.Event()

    async def parked_persisted(self: Room, update_id: int) -> None:
        committed.set()
        await apply.wait()

    monkeypatch.setattr(Room, "_persisted", parked_persisted)
    writing = asyncio.create_task(edit(network, record_id, typist.id, add_name("In flight")))
    try:
        await asyncio.wait_for(committed.wait(), 10)
        in_database = await stored(db_engine, record_id)
        assert in_database.counts == (0, 0, 0, 1, 1) and in_database.draft is not None

        # Checked between the commit and the apply: the old content with the old state.
        checked = (await validate(served, editor, record_id)).json()
        (state,) = checked["draft_states"]
        assert state["last_update_id"] != in_database.draft.last_update_id
        assert names((await network.rooms.snapshot(record_id)).jsonld) == ["Ada"]
        before = fingerprint(in_database)

        unapplied = await publish(served, editor, record_id, draft_states=checked["draft_states"])
        assert outcome(unapplied) == (409, errors.DRAFT_CHANGED)  # draft_unchanged, locked
        assert fingerprint(await stored(db_engine, record_id)) == before
    finally:
        apply.set()
    await asyncio.wait_for(writing, 10)

    applied = await publish(served, editor, record_id, draft_states=checked["draft_states"])
    assert outcome(applied) == (409, errors.DRAFT_CHANGED)  # the comparison
    assert fingerprint(await stored(db_engine, record_id)) == before

    seen = (await validate(served, editor, record_id)).json()
    (now,) = seen["draft_states"]
    assert now["last_update_id"] == in_database.draft.last_update_id
    published = await publish(served, editor, record_id, draft_states=seen["draft_states"])
    assert published.status_code == 200, published.text
    final = await stored(db_engine, record_id)
    assert final.record is not None and names(final.record.data) == ["Ada", "In flight"]


async def test_an_edit_of_a_stub_while_the_publish_holds_its_locks_waits_and_is_refused(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The third link, on a stub: its draft row is locked from ``draft_unchanged`` to the commit."""
    editor = await caller(db_engine)
    maker_id, maker_uri = await new_draft(served, editor, "Person", person("Ada"))
    object_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    last = max(object_id, maker_id)
    states = await validated_states(served, editor, object_id)
    locked, release = asyncio.Event(), asyncio.Event()
    unchanged = store.draft_unchanged

    async def parked_unchanged(session: Any, record_id: UUID, *args: Any) -> bool:
        found = await unchanged(session, record_id, *args)
        if record_id == last:
            locked.set()
            await release.wait()
        return found

    monkeypatch.setattr(service.store, "draft_unchanged", parked_unchanged)
    publishing = asyncio.create_task(
        publish(served, editor, object_id, NO_PRIMARY_NAME, draft_states=states)
    )
    try:
        await asyncio.wait_for(locked.wait(), 10)
        late = asyncio.create_task(edit(network, maker_id, editor.id, add_name("Too late")))
        await eventually(waiting(db_engine, 1), what="the stub's update waits for the publish")
        assert not late.done()
    finally:
        release.set()

    response = await asyncio.wait_for(publishing, 20)
    assert response.status_code == 200, response.text
    assert response.json()["published"] == [str(object_id), str(maker_id)]
    with pytest.raises(DraftSupersededError):
        await late
    maker = await stored(db_engine, maker_id)
    assert maker.counts == (1, 1, 1, 0, 0)
    assert maker.record is not None and names(maker.record.data) == ["Ada"]


async def test_an_edit_that_arrives_during_the_transaction_waits_and_is_refused(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other order: the publish holds its locks first. The update must not slip in."""
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    in_transaction, release = asyncio.Event(), asyncio.Event()
    upsert = service.upsert_entity_labels_for_record

    async def parked_upsert(*args: Any, **kwargs: Any) -> None:
        in_transaction.set()
        await release.wait()
        await upsert(*args, **kwargs)

    monkeypatch.setattr(service, "upsert_entity_labels_for_record", parked_upsert)
    publishing = asyncio.create_task(publish(served, editor, record_id))
    await asyncio.wait_for(in_transaction.wait(), 10)
    late = asyncio.create_task(edit(network, record_id, editor.id, add_name("Too late")))
    await eventually(waiting(db_engine, 1), what="the update waits for the publish")
    assert not late.done()
    release.set()

    response = await publishing
    assert response.status_code == 200, response.text
    with pytest.raises(DraftSupersededError):
        await late
    after = await stored(db_engine, record_id)
    assert after.counts == (1, 1, 1, 0, 0)
    assert after.record is not None and names(after.record.data) == ["Ada"]
    # The next draft is a new hydration of the published version, at the next epoch.
    assert await open_draft(network, record_id) == 1
    assert names((await network.rooms.snapshot(record_id)).jsonld) == ["Ada"]


async def test_a_room_loaded_during_the_transaction_starts_from_the_published_version(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``crdt-ws`` loading the draft (after a restart, say) while it is being published.

    The load reads ``records`` and then ``crdt_drafts``. If the publish did not hold the
    ``records`` row from the start, the load could read the old version, find the draft gone,
    and hydrate a second draft of the old epoch from the old data; or the two would deadlock.
    """
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    await edit(network, record_id, editor.id, add_name("Second name"))
    locked, release = asyncio.Event(), asyncio.Event()
    known_reference_ids = service.known_reference_ids

    async def parked(*args: Any, **kwargs: Any) -> set[str]:
        locked.set()  # every lock is held, nothing is written yet
        await release.wait()
        return await known_reference_ids(*args, **kwargs)

    monkeypatch.setattr(service, "known_reference_ids", parked)
    publishing = asyncio.create_task(publish(served, editor, record_id))
    await asyncio.wait_for(locked.wait(), 10)
    await crash(network.rooms)  # the room leaves memory without touching the database
    loading = asyncio.create_task(network.rooms.open(record_id))
    await eventually(waiting(db_engine, 1), what="the load waits for the publish")
    release.set()

    response = await asyncio.wait_for(publishing, 20)
    assert response.status_code == 200, response.text
    room = await asyncio.wait_for(loading, 20)
    assert (room.draft_epoch, room.base_version) == (1, 1)
    assert names(room.snapshot(NOTHING_KNOWN).jsonld) == ["Ada", "Second name"]
    after = await stored(db_engine, record_id)
    assert after.record is not None and after.draft is not None
    assert (after.record.version, after.record.draft_epoch) == (1, 1)
    # The close that follows the publish names epoch 0 and leaves the new draft alone.
    assert (after.draft.draft_epoch, after.draft.base_version) == (1, 1)
    assert await network.rooms.get(record_id) is room


# -- a crash before the commit ------------------------------------------------------------------


class Crash(Exception):
    """Stands for the process dying inside the transaction."""


def crash_on_call(monkeypatch: pytest.MonkeyPatch, target: Any, name: str, call: int) -> None:
    """Make the ``call``-th call of ``target.name`` raise ``Crash`` (earlier calls are real)."""
    real = getattr(target, name)
    calls = 0

    def crashing(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == call:
            raise Crash(name)
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, crashing)


@pytest.mark.parametrize(
    ("target", "name", "call"),
    [
        (service, "_render", 1),  # before the first write
        (service, "upsert_entity_labels_for_record", 1),  # record, revision and event written
        (store, "delete_draft", 1),  # the first record complete but for its draft
        (service, "_render", 2),  # the first record complete, the second not started
        (service, "upsert_entity_labels_for_record", 2),
        (service, "_resolve_schema_findings", 2),  # the second record's label written
        (store, "delete_draft", 2),  # everything written, one statement before the commit
    ],
)
async def test_a_crash_before_the_commit_leaves_everything_as_it_was(
    served: Served,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    target: Any,
    name: str,
    call: int,
) -> None:
    editor = await caller(db_engine)
    maker_id, maker_uri = await new_draft(served, editor, "Person", person("Ada"))
    await edit(network, maker_id, editor.id, add_name("A. A. Lovelace"))
    # A published record with a new draft, so that there is a published state to keep.
    object_id, object_uri = await new_draft(served, editor, "HumanMadeObject", painting("Engine"))
    assert (await publish(served, editor, object_id, NO_PRIMARY_NAME)).status_code == 200
    await network.rooms.open(
        object_id,
        content=new_record_data(
            "HumanMadeObject",
            object_uri,
            1,
            painting("Engine", maker_uri),
            label_language="en",
            known=NOTHING_KNOWN,
        ),
    )
    await edit(network, object_id, editor.id, add_name("Analytical Engine"))
    bundle = (object_id, maker_id)
    for record_id in bundle:
        await add_finding(db_engine, record_id, "LAE-SCHEMA-required")
    before = [fingerprint(await stored(db_engine, record_id)) for record_id in bundle]
    drafts = [(await network.rooms.snapshot(record_id)).jsonld for record_id in bundle]

    with monkeypatch.context() as patched:
        crash_on_call(patched, target, name, call)
        with pytest.raises(Crash):
            await publish(served, editor, object_id, NO_PRIMARY_NAME)

    assert [fingerprint(await stored(db_engine, record_id)) for record_id in bundle] == before
    assert [(await network.rooms.snapshot(record_id)).jsonld for record_id in bundle] == drafts
    assert await lock_waiters(db_engine) == 0

    # Nothing is left half done: the same publish now goes through.
    response = await publish(served, editor, object_id, NO_PRIMARY_NAME)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "version": 2,
        "published": [str(object_id), str(maker_id)],
        "draft_epoch": 2,
    }
    assert (await stored(db_engine, object_id)).counts == (2, 2, 1, 0, 0)
    assert (await stored(db_engine, maker_id)).counts == (1, 1, 1, 0, 0)
    for record_id in bundle:
        (finding,) = (await stored(db_engine, record_id)).findings
        assert (finding.status, finding.resolved_by) == (QaFindingStatus.RESOLVED, editor.id)


# -- entity_labels rows shared by two publishes --------------------------------------------------


async def test_publishes_that_harvest_onto_each_others_label_rows_both_succeed(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.10 §4: "Deadlock: must not occur". Two concepts cite each other with a metatype.

    Each publish writes the ``entity_labels`` row of its own record and then, in the metatype
    harvest (ADR-0032), the row of the concept it cites, which is the other publish's record.
    Before Step 2.5 the ``records`` locks did not order these, both publishes could hold their
    own label row and wait for the other's, and PostgreSQL aborted one (40P01; issue #178 made
    that publish run its write transaction again). Since Step 2.5 each publish also locks the
    record it cites ``FOR SHARE``, in the one UUID order of L1 (contract 2.5 §3.1), so the two
    queue at the ``records`` rows: the first is parked at its harvest holding every lock, the
    second is confirmed waiting for one, and neither is aborted or run again. The 40P01 retry,
    still needed against other writers of ``entity_labels``, is the next test's subject.
    """
    editor = await caller(db_engine)
    concepts = [
        await new_draft(served, editor, "Type", person(name)) for name in ("Oil", "Tempera")
    ]
    for record_id, _ in concepts:
        assert (await publish(served, editor, record_id)).status_code == 200
    for (record_id, _), (_, other_uri) in zip(concepts, reversed(concepts), strict=True):
        published = (await stored(db_engine, record_id)).record
        assert published is not None
        metatype = {"id": f"https://vocab.example.org/metatype/{record_id}", "type": "Type"}
        cited = {"id": other_uri, "type": "Type", "classified_as": [metatype]}
        await network.rooms.open(record_id, content={**published.data, "classified_as": [cited]})

    arrived = 0
    first_arrived, release = asyncio.Event(), asyncio.Event()
    harvest = upsert.harvest_record_metatypes

    async def first_waits(*args: Any, **kwargs: Any) -> int:
        nonlocal arrived
        arrived += 1
        if arrived == 1:
            first_arrived.set()  # this transaction holds its records locks and its label row
            await release.wait()
        return await harvest(*args, **kwargs)

    monkeypatch.setattr(upsert, "harvest_record_metatypes", first_waits)
    racing = asyncio.gather(
        *(publish(served, editor, record_id) for record_id, _ in concepts),
        return_exceptions=True,
    )
    await asyncio.wait_for(first_arrived.wait(), 10)
    await eventually(waiting(db_engine, 1), what="the other publish waits for a records lock")
    assert arrived == 1
    release.set()
    responses = await asyncio.wait_for(racing, timeout=20)

    assert [getattr(response, "status_code", repr(response)) for response in responses] == [
        200,
        200,
    ]
    for record_id, _ in concepts:
        after = await stored(db_engine, record_id)
        assert after.record is not None and after.label is not None
        assert (after.record.version, after.counts) == (2, (2, 2, 1, 0, 0))
        assert after.label.metatype_uris != []
    assert arrived == 2  # each write transaction ran once: no deadlock, nothing run again


async def test_a_publish_that_keeps_deadlocking_fails_and_writes_nothing(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``WRITE_ATTEMPTS`` transactions, then the error is passed on; other errors at once."""
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    before = fingerprint(await stored(db_engine, record_id))
    attempts = 0

    def failing(sqlstate: str) -> Any:
        async def write_bundle(*args: Any, **kwargs: Any) -> Any:
            nonlocal attempts
            attempts += 1
            cause = Exception("aborted")
            cause.sqlstate = sqlstate  # type: ignore[attr-defined]
            raise DBAPIError("UPDATE entity_labels", None, cause)

        return write_bundle

    monkeypatch.setattr(service, "_write_bundle", failing(service.DEADLOCK_DETECTED))
    with pytest.raises(DBAPIError):
        await publish(served, editor, record_id)
    assert attempts == service.WRITE_ATTEMPTS
    monkeypatch.setattr(service, "_write_bundle", failing("23505"))
    with pytest.raises(DBAPIError):
        await publish(served, editor, record_id)
    assert attempts == service.WRITE_ATTEMPTS + 1
    assert fingerprint(await stored(db_engine, record_id)) == before
    monkeypatch.undo()
    assert (await publish(served, editor, record_id)).status_code == 200


async def test_a_publish_aborted_as_a_deadlock_by_postgresql_is_run_again_and_succeeds(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #178, kept after Step 2.5 took away the cycle the harvest test above used to make.

    The first write transaction writes the whole bundle and is then aborted with SQLSTATE 40P01
    raised by PostgreSQL itself, so the error has the shape the driver really gives it (the test
    above builds one by hand). The publish must roll all of it back, run the write step again
    and answer 200 with exactly one version, revision and event.
    """
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    write = service._write_bundle
    attempts = 0

    async def aborted_once(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        records = await write(session, *args, **kwargs)
        if attempts == 1:
            await session.flush()  # everything of the bundle is written, then:
            await session.execute(
                text(
                    "DO $$ BEGIN RAISE EXCEPTION 'deadlock detected' "
                    "USING ERRCODE = '40P01'; END $$"
                )
            )
        return records

    monkeypatch.setattr(service, "_write_bundle", aborted_once)
    response = await publish(served, editor, record_id)

    assert response.status_code == 200, response.text
    assert attempts == 2
    after = await stored(db_engine, record_id)
    assert after.record is not None
    assert (after.record.version, after.counts) == (1, (1, 1, 1, 0, 0))
    assert response.json()["version"] == 1


# -- Step 2.5: reference targets under the publish's locks (contract 2.5 §3.3, issue #181) -------


def park_at(
    monkeypatch: pytest.MonkeyPatch, name: str, *, after: bool = False
) -> tuple[asyncio.Event, asyncio.Event]:
    """Park the next publish at ``service.<name>`` (before the call, or after it returned).

    Returns ``(parked, release)``: ``parked`` is set once the publish is there; it goes on when
    the test sets ``release``. Only the first call parks.
    """
    real = getattr(service, name)
    parked, release = asyncio.Event(), asyncio.Event()

    async def parking(*args: Any, **kwargs: Any) -> Any:
        first = not parked.is_set()
        if first and not after:
            parked.set()
            await release.wait()
        result = await real(*args, **kwargs)
        if first and after:
            parked.set()
            await release.wait()
        return result

    monkeypatch.setattr(service, name, parking)
    return parked, release


REFERENCE_PATH = "/produced_by/carried_out_by/0"
"""Where ``painting(title, uri)`` refers to ``uri``."""


async def accepted_warnings(app: Served, who: Caller, record_id: UUID) -> list[dict[str, Any]]:
    """The warnings a publish of the record shows (it is refused with them; nothing written)."""
    response = await publish(app, who, record_id)
    assert outcome(response) == (409, errors.WARNINGS_NOT_ACCEPTED), response.text
    return [
        {"code": item["code"], "path": item["path"], "record_id": record_id}
        for record_id, items in response.json()["params"]["records"].items()
        for item in items
    ]


async def published_target(app: Served, who: Caller) -> tuple[UUID, str]:
    record_id, uri = await new_draft(app, who, "Person", person("Ada"))
    assert (await publish(app, who, record_id)).status_code == 200
    return record_id, uri


async def published_with_draft(
    app: Served, net: Network, who: Caller, template: dict[str, Any]
) -> tuple[UUID, str]:
    """A ``HumanMadeObject`` published at version 1 without references, then a draft of
    ``template``."""
    record_id, uri = await new_draft(app, who, "HumanMadeObject", painting("Engine"))
    assert (await publish(app, who, record_id, NO_PRIMARY_NAME)).status_code == 200
    content = new_record_data(
        "HumanMadeObject", uri, 1, template, label_language="en", known=NOTHING_KNOWN
    )
    await net.rooms.open(record_id, content=content)
    return record_id, uri


def draft_fingerprint(state: Stored) -> tuple[Any, ...]:
    """A failed publish leaves version, revisions, events, the draft row and its last update."""
    assert state.record is not None and state.draft is not None
    return (
        state.record.version,
        state.record.draft_epoch,
        state.counts,
        state.draft.draft_epoch,
        state.draft.last_update_id,
    )


async def test_a_target_deleted_after_validation_fails_the_publish_with_rule_004(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The #181 test: the delete commits between the publish's validation and its first lock."""
    editor = await caller(db_engine)
    target_id, target = await published_target(curated.served, editor)
    referrer_id, _ = await published_with_draft(
        curated.served, network, editor, painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    before = draft_fingerprint(await stored(db_engine, referrer_id))
    parked, release = park_at(monkeypatch, "_write_bundle")
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)  # validated, checked, no lock taken yet
        deleted = await delete(curated, editor.headers, target_id)
        assert deleted.status_code == 200, deleted.text  # nothing published refers to it
        release.set()
        response = await asyncio.wait_for(publishing, 20)

        assert outcome(response) == (422, errors.VALIDATION_FAILED)
        diagnostics = response.json()["params"]["records"][str(referrer_id)]
        rule_004 = [item for item in diagnostics if item["code"] == "LAE-RULE-004"]
        assert [(item["path"], item["params"], item["severity"]) for item in rule_004] == [
            (REFERENCE_PATH, {"uri": target}, "violation")
        ]
        assert draft_fingerprint(await stored(db_engine, referrer_id)) == before
        gone = await stored(db_engine, target_id)
        assert gone.record is not None
        assert (gone.record.status.value, gone.record.version) == ("deleted", 2)
    finally:
        release.set()  # never leave it parked holding its locks


async def test_a_publish_holding_its_target_makes_the_delete_wait_then_refuse(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delete-vs-publish race: the publish holds the target ``FOR SHARE`` when the delete
    asks for it ``FOR UPDATE``; the delete then finds the new referrer in PostgreSQL."""
    editor = await caller(db_engine)
    target_id, target = await published_target(curated.served, editor)
    referrer_id, referrer = await new_draft(
        curated.served, editor, "HumanMadeObject", painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    target_before = fingerprint(await stored(db_engine, target_id))
    parked, release = park_at(monkeypatch, "lock_records", after=True)
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)  # every lock held, nothing written
        deleting = asyncio.create_task(delete(curated, editor.headers, target_id))
        await eventually(waiting(db_engine, 1), what="the delete waits for the target's row")
        assert not deleting.done()
        release.set()
        response = await asyncio.wait_for(publishing, 20)
        refused = await asyncio.wait_for(deleting, 20)

        assert response.status_code == 200, response.text
        assert outcome(refused) == (409, "LAE-REC-007")
        assert refused.json()["params"] == {"total": 1, "records": [referrer], "vocabularies": []}
        index = curated.qlever
        assert (
            isinstance(index, IndexClient) and held_by(index.store) == set()
        )  # found by PostgreSQL
        assert fingerprint(await stored(db_engine, target_id)) == target_before
    finally:
        release.set()  # never leave it parked holding its locks


async def test_a_target_merged_after_validation_fails_the_publish(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    target_id, target = await published_target(curated.served, editor)
    other_id, _ = await published_target(curated.served, editor)
    referrer_id, _ = await published_with_draft(
        curated.served, network, editor, painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    before = draft_fingerprint(await stored(db_engine, referrer_id))
    parked, release = park_at(monkeypatch, "lock_records")
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)
        async with AsyncSession(db_engine) as session:
            await session.execute(
                text("UPDATE records SET status = 'merged', merged_into = :into WHERE id = :id"),
                {"into": other_id, "id": target_id},
            )
            await session.commit()
        release.set()
        response = await asyncio.wait_for(publishing, 20)

        assert outcome(response) == (409, errors.TARGET_CHANGED)
        assert response.json()["params"] == {"id": str(target_id), "status": "merged", "version": 1}
        assert draft_fingerprint(await stored(db_engine, referrer_id)) == before
    finally:
        release.set()  # never leave it parked holding its locks


async def test_a_new_unpublished_target_after_validation_fails_the_publish(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row appears after the publish read its targets and before it locked them."""
    editor = await caller(db_engine)
    target = new_uri()  # no row yet: an unresolved reference at collect
    referrer_id, _ = await published_with_draft(
        curated.served, network, editor, painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    before = draft_fingerprint(await stored(db_engine, referrer_id))
    parked, release = park_at(monkeypatch, "lock_records")
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)
        created = await insert_record(
            db_engine, titled_record(target, "New", "Nouveau", "https://vocab.test/t"), version=0
        )
        release.set()
        response = await asyncio.wait_for(publishing, 20)

        assert outcome(response) == (409, errors.TARGET_CHANGED)
        assert response.json()["params"] == {
            "id": str(created.id),
            "status": "active",
            "version": 0,
        }
        assert draft_fingerprint(await stored(db_engine, referrer_id)) == before
    finally:
        release.set()  # never leave it parked holding its locks


async def test_an_unpublished_target_that_was_not_bundled_fails_the_publish(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 2.5 §3.3 item 10: the row appears after collect but before the write step reads
    its targets, so it is locked like any target and refused for its ``version = 0`` (the test
    above has it appear later still, where the re-read of item 9 finds it)."""
    editor = await caller(db_engine)
    target = new_uri()  # no row yet: an unresolved reference at collect
    referrer_id, _ = await published_with_draft(
        curated.served, network, editor, painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    before = draft_fingerprint(await stored(db_engine, referrer_id))
    parked, release = park_at(monkeypatch, "_write_bundle")
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)  # validated; its targets not read yet
        created = await insert_record(
            db_engine, titled_record(target, "New", "Nouveau", "https://vocab.test/t"), version=0
        )
        release.set()
        response = await asyncio.wait_for(publishing, 20)

        assert outcome(response) == (409, errors.TARGET_CHANGED)
        assert response.json()["params"] == {
            "id": str(created.id),
            "status": "active",
            "version": 0,
        }
        assert draft_fingerprint(await stored(db_engine, referrer_id)) == before
    finally:
        release.set()  # never leave it parked holding its locks


async def test_crossing_publishes_lock_in_one_order_and_both_succeed(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refers to B and B to A. Each publish locks its own row ``FOR UPDATE`` and the other's
    ``FOR SHARE``; in one UUID order they queue. Locked bundle first, then targets, the two
    would deadlock and one would run its write transaction again."""
    editor = await caller(db_engine)
    first_id, first = await new_draft(served, editor, "Group", person("First workshop"))
    assert (await publish(served, editor, first_id)).status_code == 200
    second_id, second = await new_draft(
        served,
        editor,
        "Group",
        {**person("Second workshop"), "member_of": [{"id": first, "type": "Group"}]},
    )
    assert (await publish(served, editor, second_id)).status_code == 200
    first_data = (await stored(db_engine, first_id)).record
    assert first_data is not None
    await network.rooms.open(
        first_id, content={**first_data.data, "member_of": [{"id": second, "type": "Group"}]}
    )
    assert (await publish(served, editor, first_id)).status_code == 200
    for record_id in (first_id, second_id):
        record = (await stored(db_engine, record_id)).record
        assert record is not None
        await network.rooms.open(record_id, content=record.data)  # a draft of each
    versions = {first_id: 2, second_id: 1}

    arrived = 0
    both = asyncio.Event()
    write = service._write_bundle

    async def together(*args: Any, **kwargs: Any) -> Any:
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        await both.wait()  # both validated; released into their locks together
        return await write(*args, **kwargs)

    monkeypatch.setattr(service, "_write_bundle", together)

    # A write step that locks in more than one call (bundle first, targets later) must not get
    # its later rows before the other publish holds its first ones: that is the interleaving in
    # which such an order deadlocks. In one call (one global order) nothing waits here.
    first_locked: set[asyncio.Task[Any] | None] = set()
    both_hold_some = asyncio.Event()
    calls: dict[asyncio.Task[Any] | None, int] = {}
    lock = service.lock_records

    async def lock_in_steps(*args: Any, **kwargs: Any) -> Any:
        task = asyncio.current_task()
        calls[task] = calls.get(task, 0) + 1
        if calls[task] > 1:
            await asyncio.wait_for(both_hold_some.wait(), 10)
        result = await lock(*args, **kwargs)
        first_locked.add(task)
        if len(first_locked) == 2:
            both_hold_some.set()
        return result

    monkeypatch.setattr(service, "lock_records", lock_in_steps)
    responses = await asyncio.wait_for(
        asyncio.gather(publish(served, editor, first_id), publish(served, editor, second_id)),
        timeout=20,
    )

    assert [response.status_code for response in responses] == [200, 200]
    for record_id, version in versions.items():
        after = await stored(db_engine, record_id)
        assert after.record is not None and after.record.version == version + 1
    assert arrived == 2  # each write step ran once: no deadlock, nothing run again


async def test_a_publish_does_not_block_edits_of_the_records_it_refers_to(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Targets are locked ``FOR SHARE``; ``crdt-ws`` appends take ``FOR KEY SHARE``."""
    editor = await caller(db_engine)
    target_id, target = await published_target(curated.served, editor)
    await open_draft(network, target_id)
    referrer_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", painting("Engine", target)
    )
    accepted = await accepted_warnings(curated.served, editor, referrer_id)
    parked, release = park_at(monkeypatch, "lock_records", after=True)
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, referrer_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)  # the target is held FOR SHARE
        editing = asyncio.create_task(edit(network, target_id, editor.id, add_name("Edited")))

        async def settled() -> bool:
            return editing.done() or await lock_waiters(db_engine) > 0

        await eventually(settled, what="the edit finishes or waits")
        assert editing.done() and await lock_waiters(db_engine) == 0
        await editing  # acknowledged: persisted before the publish ended
        release.set()
        assert (await asyncio.wait_for(publishing, 20)).status_code == 200
        assert names((await network.rooms.snapshot(target_id)).jsonld) == ["Ada", "Edited"]
    finally:
        release.set()  # never leave it parked holding its locks
