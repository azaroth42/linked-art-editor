"""The Review Inbox filters of ``GET /api/drafts`` (contract 2.9 §2.5; tests 31-32).

``contributor``, ``validation`` (repeatable) and ``expires_within`` are Editor-only, AND between
parameters and OR between ``validation`` values. Every test's drafts are fresh records in a
shared database, so assertions look at this test's records only.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.collab import summary
from lae.db.models import DraftValidationStatus, UserKind
from tests.auth.conftest import Served
from tests.collab.conftest import person_user
from tests.publish.conftest import Caller, Network, caller, edit, new_draft, person
from tests.publish.test_publish import add_name

TTL_DAYS = 5


async def summarise(
    engine: AsyncEngine, record_id: UUID, status: DraftValidationStatus, violations: int = 0
) -> None:
    """Store a summary of the draft's current state."""
    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                text("SELECT draft_epoch, last_update_id FROM crdt_drafts WHERE record_id = :id"),
                {"id": record_id},
            )
        ).one()
    await summary.store_summary(
        async_sessionmaker(engine),
        record_id,
        row.draft_epoch,
        row.last_update_id,
        summary._Summary(status, violations=violations),
    )


async def expiring_in_two_hours(engine: AsyncEngine, record_id: UUID) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE crdt_drafts SET last_activity_at = "
                "now() - make_interval(days => :days) + interval '2 hours' WHERE record_id = :id"
            ),
            {"days": TTL_DAYS, "id": record_id},
        )


class Drafts:
    """Three drafts by one Editor: ``by_human`` (a Collaborator edited it; summary ``ok``),
    ``by_agent`` (an agent edited it; ``violations``) and ``expiring`` (no edit, no summary,
    expiring in two hours)."""

    def __init__(self, editor: Caller, collaborator: Caller, agent: UUID) -> None:
        self.editor = editor
        self.collaborator = collaborator
        self.agent = agent
        self.by_human = self.by_agent = self.expiring = UUID(int=0)

    @property
    def mine(self) -> set[str]:
        return {str(self.by_human), str(self.by_agent), str(self.expiring)}


@pytest.fixture
async def drafts(served: Served, network: Network, db_engine: AsyncEngine) -> Drafts:
    editor = await caller(db_engine)
    collaborator = await caller(db_engine, "Collaborator")
    agent = await person_user(db_engine, "Collaborator", kind=UserKind.AGENT, name="Agent")
    found = Drafts(editor, collaborator, agent)
    found.by_human, _ = await new_draft(served, editor, "Person", person("Ada"))
    await edit(network, found.by_human, collaborator.id, add_name("By a person"))
    await summarise(db_engine, found.by_human, DraftValidationStatus.OK)
    found.by_agent, _ = await new_draft(served, editor, "Person", person("Bea"))
    await edit(network, found.by_agent, agent, add_name("By an agent"))
    await summarise(db_engine, found.by_agent, DraftValidationStatus.VIOLATIONS, violations=1)
    found.expiring, _ = await new_draft(served, editor, "Person", person("Cy"))
    await expiring_in_two_hours(db_engine, found.expiring)
    return found


async def listed(served: Served, who: Caller, query: str) -> Any:
    return await served.client.get(f"/api/drafts{query}", headers=who.headers)


# -- 31 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", {"by_human", "by_agent", "expiring"}),
        ("?contributor=human", {"by_human"}),
        ("?contributor=agent", {"by_agent"}),
        ("?contributor={collaborator}", {"by_human"}),
        ("?contributor={editor}", {"by_human", "by_agent", "expiring"}),  # the creator
        ("?contributor={agent}", {"by_agent"}),
        ("?validation=ok", {"by_human"}),
        ("?validation=ok&validation=violations", {"by_human", "by_agent"}),
        ("?validation=unchecked", {"expiring"}),
        ("?validation=blocked", set()),
        ("?expires_within=3", {"expiring"}),
        ("?expires_within=1", set()),
        ("?expires_within=120", {"by_human", "by_agent", "expiring"}),
        ("?contributor=human&validation=ok&validation=unchecked", {"by_human"}),
        ("?contributor={editor}&validation=unchecked&expires_within=3", {"expiring"}),
        ("?contributor=agent&expires_within=3", set()),
    ],
)
async def test_filters(served: Served, drafts: Drafts, query: str, expected: set[str]) -> None:
    filled = query.format(
        editor=drafts.editor.id, collaborator=drafts.collaborator.id, agent=drafts.agent
    )
    response = await listed(served, drafts.editor, filled)
    assert response.status_code == 200, response.text
    found = {entry["record_id"] for entry in response.json()} & drafts.mine
    assert found == {str(getattr(drafts, name)) for name in expected}


@pytest.mark.parametrize(
    "query",
    [
        "?expires_within=0",
        f"?expires_within={24 * TTL_DAYS + 1}",
        "?expires_within=soon",
        "?validation=fine",
        "?contributor=someone",
    ],
)
async def test_out_of_range_filters_are_422(served: Served, drafts: Drafts, query: str) -> None:
    response = await listed(served, drafts.editor, query)
    assert response.status_code == 422, response.text


# -- 32 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query", ["?contributor=human", "?validation=ok", "?expires_within=3", "?validation=unchecked"]
)
async def test_filters_are_editor_only(served: Served, drafts: Drafts, query: str) -> None:
    response = await listed(served, drafts.collaborator, query)
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "LAE-AUTH-001"

    unfiltered = await listed(served, drafts.collaborator, "")
    assert unfiltered.status_code == 200, unfiltered.text
    entries = {entry["record_id"]: entry for entry in unfiltered.json()}
    assert set(entries) == {str(drafts.by_human)}  # their own: the draft they contributed to
    assert entries[str(drafts.by_human)]["validation"]["status"] == "ok"
