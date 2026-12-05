"""Fixtures and helpers for the merge and unmerge tests (Step 2.6, contract 2.6 §5).

The stack is the delete tests' (``tests.curation.conftest``): the real ``api`` and an in-process
real ``crdt-ws`` on the test database; the index is the store-backed ``IndexClient`` fed by the
worker's ``process_batch`` (``sync``); ``curated.qlever`` may be a real QLever client for the
tests marked **(QLever)** (``backend``).

Interleavings are forced by parking a merge, an unmerge or a publish at a patched call and
confirming the other side waits on a lock in ``pg_stat_activity`` (``waiting``); nothing sleeps.
Every parked call is released in a ``finally``.

"Fingerprint" (``fingerprint``) = the rows of ``records``, ``record_revisions``,
``outbox_events``, ``entity_labels``, ``crdt_drafts``, ``crdt_updates`` and ``merge_batches`` of
the records a test created.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.auth import ROLE_PERMISSIONS, CurrentUser
from lae.bootstrap.common import asyncpg_dsn
from lae.crdt.client import CrdtWsClient
from lae.db.models import UserKind
from lae.rdf import expand_to_ntriples
from lae.settings import Settings
from lae.sync.active import IndexClients
from lae.sync.events import Mode, build_event_update
from lae.sync.qlever_client import QLeverClient
from tests.api.conftest import insert_record, new_uri
from tests.curation.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    IndexClient,
    StartQLever,
    backend_fixture,
    curated_fixture,
    fresh_index_fixture,
    index_fixture,
    lock_waiters,
    outcome,
    qlever_server_fixture,
    sync,
    waiting,
)
from tests.publish.conftest import Caller, add_alias, caller
from tests.sync.conftest import (  # noqa: F401  (fixtures)
    clients_of,
    conn,
    editor,
    network,
    person,
    publish_new,
    served,
)

CONTEXT = "https://linked.art/ns/v1/linked-art.json"
REFERENCE_PATH = "/produced_by/carried_out_by/0"
"""Where ``engine(title, uri)`` refers to ``uri``."""


def engine_template(title: str, *makers: str) -> dict[str, Any]:
    """A ``HumanMadeObject`` whose Production was carried out by ``makers`` (URIs)."""
    template: dict[str, Any] = {
        "_label": title,
        "identified_by": [{"type": "Name", "content": title}],
    }
    if makers:
        template["produced_by"] = {
            "type": "Production",
            "carried_out_by": [{"id": maker, "type": "Person"} for maker in makers],
        }
    return template


async def published_person(curated: Curated, who: Caller, name: str) -> tuple[UUID, str]:
    return await publish_new(curated.served, who, person(name))


async def published_referrer(
    curated: Curated, who: Caller, *targets: str, title: str = "Engine"
) -> tuple[UUID, str]:
    """A published ``HumanMadeObject`` that refers to ``targets``."""
    return await publish_new(
        curated.served, who, engine_template(title, *targets), "HumanMadeObject"
    )


async def merge(
    app: Curated,
    who: Caller,
    source: UUID,
    target: UUID,
    *,
    plan: bool = False,
    field_plan: dict[str, str] | None = None,
    versions: tuple[int, int] | None = None,
) -> httpx.Response:
    """``POST /api/records/{source}/merge-into/{target}`` (``?plan=1`` with ``plan``)."""
    body: dict[str, Any] = {"field_plan": field_plan}
    if versions is not None:
        body["source_version"], body["target_version"] = versions
    return await app.client.post(
        f"/api/records/{source}/merge-into/{target}",
        params={"plan": 1} if plan else {},
        json=body,
        headers=who.headers,
    )


async def merged(app: Curated, who: Caller, source: UUID, target: UUID) -> dict[str, Any]:
    """Merge and return the ``MergeResult`` (asserts 200)."""
    response = await merge(app, who, source, target)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def unmerge(
    app: Curated, who: Caller, batch: str | UUID, *, plan: bool = False, discard: bool = False
) -> httpx.Response:
    """``POST /api/merge-batches/{batch}/unmerge``."""
    return await app.client.post(
        f"/api/merge-batches/{batch}/unmerge",
        params={"plan": 1} if plan else {},
        json={"discard_target_edits": discard},
        headers=who.headers,
    )


def current_user(who: Caller, role: str = "Editor") -> CurrentUser:
    """The ``CurrentUser`` of ``who`` for direct service calls."""
    return CurrentUser(
        id=who.id,
        display_name="Test User",
        kind=UserKind.HUMAN,
        roles=frozenset({role}),
        permissions=frozenset(ROLE_PERMISSIONS[role]),
        via="token",
    )


@dataclass
class Services:
    """What the service functions take, from the running application."""

    sessions: async_sessionmaker[AsyncSession]
    crdt: CrdtWsClient
    settings: Settings
    qlever: IndexClients | None


def services(app: Curated) -> Services:
    state = app.app.state
    settings: Settings = state.settings
    token = settings.internal_token
    crdt = CrdtWsClient(
        state.http_client, settings.crdt_ws_url, None if token is None else token.get_secret_value()
    )
    return Services(state.sessionmaker, crdt, settings, clients_of(app.qlever))


async def fingerprint(db_url: str, ids: Collection[UUID]) -> tuple[Any, ...]:
    """The fingerprint of ``ids`` (module docstring), as tuples of column values."""
    connection = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        ordered = sorted(ids)
        uris = [
            row["uri"]
            for row in await connection.fetch(
                "SELECT uri FROM records WHERE id = ANY($1::uuid[])", ordered
            )
        ]
        queries = (
            ("SELECT * FROM records WHERE id = ANY($1::uuid[]) ORDER BY id", ordered),
            (
                "SELECT * FROM record_revisions WHERE record_id = ANY($1::uuid[]) "
                "ORDER BY record_id, version",
                ordered,
            ),
            ("SELECT * FROM outbox_events WHERE record_id = ANY($1::uuid[]) ORDER BY id", ordered),
            ("SELECT * FROM entity_labels WHERE uri = ANY($1::text[]) ORDER BY uri", uris),
            (
                "SELECT * FROM crdt_drafts WHERE record_id = ANY($1::uuid[]) ORDER BY record_id",
                ordered,
            ),
            ("SELECT * FROM crdt_updates WHERE record_id = ANY($1::uuid[]) ORDER BY id", ordered),
            (
                "SELECT * FROM merge_batches WHERE source_record_id = ANY($1::uuid[]) "
                "OR target_record_id = ANY($1::uuid[]) ORDER BY id",
                ordered,
            ),
        )
        found = []
        for query, argument in queries:
            found.append(tuple(tuple(row) for row in await connection.fetch(query, argument)))
        return tuple(found)
    finally:
        await connection.close()


async def bulk_loaded(engine: AsyncEngine, data: dict[str, Any]) -> UUID:
    """Insert a bulk-loaded record (version 1, no revision, no event); return its id."""
    record = await insert_record(engine, data)
    return record.id


async def index_record(client: QLeverClient, data: dict[str, Any]) -> None:
    """Put a bulk-loaded record's triples into the index, as ``build-index`` would have."""
    lines = frozenset(expand_to_ntriples(data, 1, record_uri=data["id"]))
    await client.update(
        build_event_update(Mode.INSERT, old_lines=frozenset(), new_lines=lines, retract_subjects=())
    )


def subjects_of(store: pyoxigraph.Store, uri: str) -> set[str]:
    """Subjects in the default graph that are ``uri`` or under ``uri/node/``."""
    return {
        quad.subject.value
        for quad in store
        if quad.subject.value == uri or quad.subject.value.startswith(uri + "/node/")
    }


def has_triple(store: pyoxigraph.Store, subject_prefix: str, obj: str) -> bool:
    """Some triple whose subject is ``subject_prefix`` or one of its nodes points at ``obj``."""
    return any(
        (
            quad.subject.value == subject_prefix
            or quad.subject.value.startswith(subject_prefix + "/")
        )
        and quad.object.value == obj
        for quad in store
    )


def new_uris(count: int) -> list[str]:
    return [new_uri() for _ in range(count)]


async def another_editor(engine: AsyncEngine) -> Caller:
    return await caller(engine)


def ids(items: Iterable[str]) -> list[UUID]:
    return [UUID(item) for item in items]


class Park:
    """Park calls of ``target.<name>`` (``after``: once they returned) until ``release``.

    Calls number ``skip`` to ``skip + calls - 1`` (counting from 0) park; ``parked`` is set when
    all of them are parked. Every other call runs through.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        target: Any,
        name: str,
        *,
        after: bool = False,
        calls: int = 1,
        skip: int = 0,
    ) -> None:
        self.real = getattr(target, name)
        self.parked = asyncio.Event()
        self.release = asyncio.Event()
        self.count = 0
        self.waiting = 0
        real = self.real

        async def parking(*args: Any, **kwargs: Any) -> Any:
            index = self.count
            self.count += 1
            held = skip <= index < skip + calls
            result = await real(*args, **kwargs) if after else None
            if held:
                self.waiting += 1
                if self.waiting == calls:
                    self.parked.set()
                await self.release.wait()
            return result if after else await real(*args, **kwargs)

        monkeypatch.setattr(target, name, parking)

    async def wait(self) -> None:
        await asyncio.wait_for(self.parked.wait(), 15)


__all__ = ["CONTEXT", "add_alias", "outcome", "waiting"]
