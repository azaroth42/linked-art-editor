"""Fixtures for the search tests: the app without a network, and label rows with their names."""

from __future__ import annotations

import secrets
import string
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.autocomplete.facts import EntityFacts, distinct_names
from lae.autocomplete.store import READY, driver_connection, write_entity
from lae.db.models import EntityLabel, EntityLabelStatus
from tests.auth.conftest import serve_app
from tests.autocomplete.support import set_state

QLEVER_URL = "http://qlever.test:7000"
AAT = "http://vocab.getty.edu/aat/"


def word() -> str:
    """A fresh lower-case word no other test uses (labels share one database)."""
    return "zq" + "".join(secrets.choice(string.ascii_lowercase) for _ in range(10))


def iri_cell(uri: str) -> str:
    return f"<{uri}>"


class NoNetwork(httpx.AsyncBaseTransport):
    """The application's outgoing transport: every request fails, and is recorded."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        raise httpx.ConnectError("no network in this test", request=request)


@asynccontextmanager
async def serve(
    db_url: str, *, network: NoNetwork | None = None, state: str | None = READY, **overrides: Any
) -> AsyncIterator[httpx.AsyncClient]:
    """The application, with a QLever that does not answer and the names tables in ``state``."""
    await set_state(db_url, state)
    async with serve_app(
        db_url, http_transport=network or NoNetwork(), qlever_url=QLEVER_URL, **overrides
    ) as running:
        yield running.client


async def put_label(
    engine: AsyncEngine,
    uri: str,
    type_name: str,
    default_label: str,
    *,
    labels: dict[str, str] | None = None,
    source: str = "local",
    status: EntityLabelStatus = EntityLabelStatus.PUBLISHED,
    updated_at: datetime | None = None,
    usage_count: int = 0,
    names: Sequence[str] = (),
    born: str | None = None,
    died: str | None = None,
    parents: dict[str, str | None] | None = None,
) -> None:
    """Insert or replace one ``entity_labels`` row (``updated_at`` defaults to now), and its rows
    in the names tables: found by its labels and ``names``, with the context given."""
    values: dict[str, Any] = {
        "type": type_name,
        "labels": labels if labels is not None else {"en": default_label},
        "default_label": default_label,
        "source": source,
        "status": status,
        "usage_count": usage_count,
    }
    if updated_at is not None:
        values["updated_at"] = updated_at
    statement = insert(EntityLabel).values(uri=uri, **values)
    statement = statement.on_conflict_do_update(index_elements=[EntityLabel.uri], set_=values)
    async with AsyncSession(engine) as session:
        await session.execute(statement)
        texts = distinct_names([*names, *values["labels"].values(), default_label])
        facts = EntityFacts(texts, born, died, parents)
        await write_entity(await driver_connection(session), uri, type_name, facts)
        await session.commit()
