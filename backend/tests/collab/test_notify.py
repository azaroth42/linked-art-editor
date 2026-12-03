"""``lae.collab.notify``: recipients, the actor rule, typed payloads, one statement, savepoint.

Contract ``docs/contracts/2.9-collab-hooks.md`` §5 tests 1-6 (§3.1 items 2-3, §3.4).
"""

from __future__ import annotations

import enum
import subprocess
import sys
import types
import typing
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import bindparam, event, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.collab import notify
from lae.collab.notify import (
    EVENT_CLASSES,
    EVENT_TYPES,
    BatchFinished,
    DraftExpiring,
    DraftStarted,
    Event,
    Mentioned,
    Notice,
    RecordDeleted,
    RecordMerged,
    RecordPublished,
    RecordUnmerged,
    emit,
    record_targets,
)
from lae.db.models import EditBatchKind, SyncState, UserKind, Watch, WatchTargetKind
from tests.api.conftest import insert_record
from tests.batch.conftest import a_set
from tests.collab.conftest import (
    Curated,
    add_watch,
    kinds,
    notes,
    person_user,
    publish_accepting,
)
from tests.publish.conftest import Caller, edit, new_draft, painting
from tests.publish.test_publish import add_name
from tests.sync.conftest import Logged, logged, named  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("fresh_index")

ALLOWED_SCALARS: tuple[type, ...] = (UUID, int, bool, datetime)


def sample(event_class: type[Event], **fields: Any) -> Event:
    """An instance of ``event_class`` with a value of its type for every field not given."""
    values: dict[str, Any] = {}
    for name, info in event_class.model_fields.items():
        if name in fields:
            values[name] = fields[name]
            continue
        annotation = info.annotation
        options = typing.get_args(annotation) if _is_optional(annotation) else (annotation,)
        kind = next(option for option in options if option is not type(None))
        if kind is UUID:
            values[name] = uuid7()
        elif kind is bool:
            values[name] = True
        elif kind is int:
            values[name] = 7
        elif kind is datetime:
            values[name] = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
        elif isinstance(kind, type) and issubclass(kind, enum.Enum):
            values[name] = next(iter(kind))
        else:
            raise AssertionError(f"{event_class.__name__}.{name}: {annotation} is not a typed id")
    return event_class(**values)


def _is_optional(annotation: Any) -> bool:
    origin = typing.get_origin(annotation)
    return origin in (typing.Union, types.UnionType) and type(None) in typing.get_args(annotation)


def every_event(actor: UUID | None, record_id: UUID) -> list[Event]:
    """One event of every ``notifications.event_type`` (batches twice: commit and revert)."""
    found: list[Event] = []
    for event_class in EVENT_CLASSES:
        fields: dict[str, Any] = {"actor_id": actor}
        if "record_id" in event_class.model_fields:
            fields["record_id"] = record_id
        if event_class is BatchFinished:
            found.append(sample(event_class, **fields, reverted=False))
            found.append(sample(event_class, **fields, reverted=True))
        else:
            found.append(sample(event_class, **fields))
    return found


def routed(event_: Event, record_id: UUID, users: list[UUID]) -> Notice:
    """The notice of ``event_`` as its writer routes it (contract §3.4 item 18)."""
    if isinstance(event_, Mentioned):
        return Notice(event_, users=users)
    return Notice(event_, watched=record_targets(record_id))


async def emitted(engine: AsyncEngine, notices: list[Notice]) -> int:
    async with AsyncSession(engine) as session, session.begin():
        return await emit(session, notices)


# -- 1 ----------------------------------------------------------------------------------------


async def test_recipients_are_watchers_contributors_and_set_watchers_once_each(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, network: Any
) -> None:
    collection_uri = f"https://data.test/id/{uuid7()}"
    collection = await insert_record(db_engine, a_set(collection_uri, "Prints"))
    record_id, _ = await new_draft(
        curated.served,
        editor,
        "HumanMadeObject",
        {
            **painting("Engine"),
            "member_of": [{"id": collection_uri, "type": "Set", "_label": "Prints"}],
        },
    )
    fan = await person_user(db_engine, "Collaborator")
    other = await person_user(db_engine, "Viewer")
    await add_watch(db_engine, fan, WatchTargetKind.RECORD, record_id)
    await add_watch(db_engine, fan, WatchTargetKind.SET, collection.id)
    await add_watch(db_engine, other, WatchTargetKind.SET, collection.id)
    await edit(network, record_id, fan, add_name("Augusta Ada"))  # fan is a contributor

    response = await publish_accepting(curated.served, editor, record_id)
    assert response.status_code == 200, response.text

    rows = await notes(db_engine, [fan, other, editor.id], "record_published")
    assert kinds(rows) == sorted([(fan, "record_published"), (other, "record_published")])
    assert all(row.payload["record_id"] == str(record_id) for row in rows)
    assert all(row.payload["version"] == 1 for row in rows)


# -- 2 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", EVENT_TYPES)
async def test_the_actor_is_never_notified(db_engine: AsyncEngine, event_type: str) -> None:
    actor = await person_user(db_engine, "Editor")
    bystander = await person_user(db_engine, "Editor")
    record_id = uuid7()
    for user in (actor, bystander):
        await add_watch(db_engine, user, WatchTargetKind.RECORD, record_id)
    (chosen,) = [
        item for item in every_event(actor, record_id) if item.notification_type() == event_type
    ]
    notice = routed(chosen, record_id, [actor, bystander])
    # The actor qualifies by every route at once: watcher, direct recipient.
    notice = Notice(chosen, watched=notice.watched, users=[actor, bystander])

    assert await emitted(db_engine, [notice]) == 1
    assert kinds(await notes(db_engine, [actor, bystander])) == [(bystander, event_type)]


# -- 3 ----------------------------------------------------------------------------------------


async def test_inactive_users_and_agents_get_nothing(db_engine: AsyncEngine) -> None:
    record_id = uuid7()
    active = await person_user(db_engine, "Editor")
    inactive = await person_user(db_engine, "Editor", active=False)
    agent = await person_user(db_engine, "Tier 1 Agent", kind=UserKind.AGENT)
    for user in (active, inactive, agent):
        await add_watch(db_engine, user, WatchTargetKind.RECORD, record_id)
    published = RecordPublished(actor_id=None, record_id=record_id, version=2)
    mention = sample(Mentioned, actor_id=None, record_id=record_id)

    count = await emitted(
        db_engine,
        [
            Notice(published, watched=record_targets(record_id), users=[inactive, agent]),
            Notice(mention, users=[active, inactive, agent]),
        ],
    )

    assert count == 2
    assert kinds(await notes(db_engine, [active, inactive, agent])) == sorted(
        [(active, "record_published"), (active, "mention")]
    )


async def test_draft_events_need_edit_draft_now(db_engine: AsyncEngine) -> None:
    record_id = uuid7()
    viewer = await person_user(db_engine, "Viewer")
    collaborator = await person_user(db_engine, "Collaborator")
    for user in (viewer, collaborator):
        await add_watch(db_engine, user, WatchTargetKind.RECORD, record_id)
    targets = record_targets(record_id)
    await emitted(
        db_engine,
        [
            Notice(RecordPublished(actor_id=None, record_id=record_id, version=1), targets),
            Notice(DraftStarted(actor_id=None, record_id=record_id, draft_epoch=1), targets),
            Notice(sample(DraftExpiring, actor_id=None, record_id=record_id), targets),
        ],
    )

    assert kinds(await notes(db_engine, [viewer, collaborator])) == sorted(
        [
            (viewer, "record_published"),
            (collaborator, "record_published"),
            (collaborator, "draft_started"),
            (collaborator, "draft_expiring"),
        ]
    )


# -- 4 ----------------------------------------------------------------------------------------


def test_every_event_class_is_listed() -> None:
    def subclasses(cls: type[Event]) -> set[type[Event]]:
        found = set(cls.__subclasses__())
        return found | {deep for sub in found for deep in subclasses(sub)}

    assert subclasses(Event) == set(EVENT_CLASSES)
    types_of = {item.notification_type() for item in every_event(None, uuid7())}
    assert types_of == set(EVENT_TYPES)


@pytest.mark.parametrize("event_class", EVENT_CLASSES, ids=lambda cls: cls.__name__)
async def test_payloads_are_typed_ids(db_engine: AsyncEngine, event_class: type[Event]) -> None:
    for name, info in event_class.model_fields.items():
        annotation = info.annotation
        options = typing.get_args(annotation) if _is_optional(annotation) else (annotation,)
        for option in options:
            assert (
                option is type(None)
                or option in ALLOWED_SCALARS
                or (isinstance(option, type) and issubclass(option, enum.Enum))
            ), f"{event_class.__name__}.{name}: {annotation} is not an id, number, enum or time"
    recipient = await person_user(db_engine, "Editor")
    item = sample(event_class, actor_id=uuid7())

    assert await emitted(db_engine, [Notice(item, users=[recipient])]) == 1

    (row,) = await notes(db_engine, [recipient])
    assert row.event_type == item.notification_type()
    assert row.payload == item.model_dump(mode="json")
    assert set(row.payload) == set(event_class.model_fields)


def test_batch_events_carry_their_kind() -> None:
    commit = sample(BatchFinished, reverted=False, batch_kind=EditBatchKind.VOCAB_MIGRATE)
    assert commit.model_dump(mode="json")["batch_kind"] == "vocab_migrate"
    assert commit.notification_type() == "batch_committed"
    assert sample(BatchFinished, reverted=True).notification_type() == "batch_reverted"
    for event_class in (RecordDeleted, RecordMerged, RecordUnmerged):
        assert event_class.model_config.get("frozen") is True
        assert event_class.model_config.get("extra") == "forbid"


# -- 5 ----------------------------------------------------------------------------------------


def statements_of() -> tuple[list[str], Any]:
    """A ``before_cursor_execute`` listener and the statements it saw."""
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    return seen, record


@pytest.mark.parametrize("shape", ["300 recipients", "250 notices"])
async def test_emit_is_one_statement_whatever_the_recipients(
    db_engine: AsyncEngine, shape: str
) -> None:
    record_id = uuid7()
    users = [await person_user(db_engine, "Viewer") for _ in range(300)]
    async with AsyncSession(db_engine) as session:
        session.add_all(
            Watch(user_id=user, target_kind=WatchTargetKind.RECORD, target_id=str(record_id))
            for user in users
        )
        await session.commit()
    if shape == "300 recipients":
        notices = [
            Notice(
                RecordPublished(actor_id=None, record_id=record_id, version=1),
                watched=record_targets(record_id),
            )
        ]
        expected = 300
    else:
        notices = [
            Notice(sample(Mentioned, actor_id=None, record_id=record_id), users=[users[n]])
            for n in range(250)
        ]
        expected = 250
    seen, record = statements_of()

    async with AsyncSession(db_engine) as session, session.begin():
        await session.execute(text("SELECT 1"))  # the transaction is open before counting
        event.listen(db_engine.sync_engine, "before_cursor_execute", record)
        try:
            count = await emit(session, notices)
        finally:
            event.remove(db_engine.sync_engine, "before_cursor_execute", record)

    assert count == expected
    assert len(seen) == 3, seen
    assert seen[0].startswith("SAVEPOINT")
    assert seen[1].lstrip().startswith("WITH notice AS") and "INSERT INTO notifications" in seen[1]
    assert seen[2].startswith("RELEASE SAVEPOINT")


async def test_the_recipient_query_uses_the_watch_index(db_engine: AsyncEngine) -> None:
    record_id = uuid7()
    notice = Notice(
        RecordPublished(actor_id=None, record_id=record_id, version=1),
        watched=record_targets(record_id),
    )
    async with AsyncSession(db_engine) as session, session.begin():
        # A small test table would be scanned whole; forbid that to show the join can use the
        # index at all (same types on both sides, no cast of target_id).
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        explain = text("EXPLAIN " + notify.INSERT_SQL).bindparams(bindparam("notices", type_=JSONB))
        plan = await session.scalars(
            explain, {"notices": [notify._row(0, notice)], "edit_draft": notify.EDIT_DRAFT}
        )
        lines = "\n".join(plan.all())
    assert "ix_watchlists_target" in lines, lines


# -- 6 ----------------------------------------------------------------------------------------


@pytest.mark.usefixtures("failing_notifications")
async def test_a_failing_emit_rolls_back_only_itself(
    db_engine: AsyncEngine,
    logged: Logged,  # noqa: F811
) -> None:
    recipient = await person_user(db_engine, "Editor")
    key = f"test:notify:{uuid7()}"
    async with AsyncSession(db_engine) as session, session.begin():
        session.add(SyncState(key=key, value={"written": True}))
        count = await emit(
            session,
            [
                Notice(
                    RecordPublished(actor_id=None, record_id=uuid7(), version=1),
                    users=[recipient],
                )
            ],
        )
        session.add(SyncState(key=key + ":after", value={"written": True}))

    assert count == 0
    async with AsyncSession(db_engine) as session:
        written = await session.scalars(
            select(SyncState.key).where(SyncState.key.in_([key, key + ":after"]))
        )
        assert sorted(written.all()) == [key, key + ":after"]
    assert await notes(db_engine, [recipient]) == []
    (failure,) = named(logged(), "notification_failed")
    assert failure["level"] == "error"
    assert failure["event_types"] == ["record_published"]
    assert "notifications refused by a test" in failure["error"]
    async with AsyncSession(db_engine) as session:
        await session.execute(text("DELETE FROM sync_state WHERE key LIKE 'test:notify:%'"))
        await session.commit()


def test_crdt_ws_does_not_import_the_validation_pipeline() -> None:
    """``lae.collab.notify`` stays light: ``crdt-ws`` imports it (contract §7)."""
    script = (
        "import sys, lae.crdt.server, lae.collab.notify\n"
        "heavy = sorted(m for m in sys.modules if m.startswith(('lae.validation', "
        "'lae.publish', 'pyshacl')))\n"
        "print(','.join(heavy))"
    )
    found = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert found == ""
