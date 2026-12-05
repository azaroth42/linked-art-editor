"""Fixtures for the sidecar dataset tests (Phase 2, Step 2.14).

No test reaches the network. ``FakeGraphStore`` plays QLever over ``httpx.MockTransport``: it
records every SPARQL Update (graph drops and inserts) and answers every query with no rows (or
with ``answer(query)``). Records are small hand-written Linked Art documents shaped like the
Getty's (``person``, ``concept``, ``place``); ``write_jsonl`` puts them in a file to load.

The sidecar tables are global, so ``clean_sidecars`` empties ``sidecar_datasets`` and every
sidecar-sourced ``entity_labels`` row before and after each test that uses it.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.db.models import SIDECAR_DATASET_IDS, EntityLabel, SidecarDataset
from lae.settings import Settings
from lae.sync.qlever_client import QLeverClient
from tests.auth.conftest import make_settings
from tests.vocab.conftest import registry  # noqa: F401 - re-exported fixture

QLEVER_URL = "http://qlever.test:7019"
CONTEXT = "https://linked.art/ns/v1/linked-art.json"
AAT = "http://vocab.getty.edu/aat/"
ULAN = "http://vocab.getty.edu/ulan/"
TGN = "http://vocab.getty.edu/tgn/"
NATIONALITY = f"{AAT}300379842"
DUTCH = f"{AAT}300111175"
PRIMARY_NAME = {"id": f"{AAT}300404670", "type": "Type", "_label": "Primary Name"}
ENGLISH = {"id": f"{AAT}300388277", "type": "Language", "_label": "English"}
DUTCH_LANGUAGE = {"id": f"{AAT}300388256", "type": "Language", "_label": "Dutch"}


def name(content: str, language: dict[str, Any] = ENGLISH) -> dict[str, Any]:
    return {
        "type": "Name",
        "content": content,
        "classified_as": [PRIMARY_NAME],
        "language": [language],
    }


def concept(number: str, label: str, *, metatype: str | None = None) -> dict[str, Any]:
    """An AAT concept record (``Type``)."""
    record: dict[str, Any] = {
        "@context": CONTEXT,
        "id": f"{AAT}{number}",
        "type": "Type",
        "_label": label,
        "identified_by": [name(label)],
    }
    if metatype is not None:
        record["classified_as"] = [{"id": metatype, "type": "Type", "_label": "metatype"}]
    return record


def person(
    number: str, label: str, *, born: str = "1606", died: str = "1669", nationality: str = DUTCH
) -> dict[str, Any]:
    """A ULAN person, Dutch (``nationality``, stated inline with its metatype), with a lifespan."""
    return {
        "@context": CONTEXT,
        "id": f"{ULAN}{number}",
        "type": "Person",
        "_label": label,
        "identified_by": [name(label), name(f"{label} (nl)", DUTCH_LANGUAGE)],
        "classified_as": [
            {
                "id": nationality,
                "type": "Type",
                "_label": "Dutch",
                "classified_as": [{"id": NATIONALITY, "type": "Type", "_label": "nationality"}],
            }
        ],
        "born": {
            "type": "Birth",
            "timespan": {
                "type": "TimeSpan",
                "begin_of_the_begin": f"{born}-01-01T00:00:00Z",
                "end_of_the_end": f"{born}-12-31T23:59:59Z",
            },
        },
        "died": {
            "type": "Death",
            "timespan": {
                "type": "TimeSpan",
                "begin_of_the_begin": f"{died}-01-01T00:00:00Z",
                "end_of_the_end": f"{died}-12-31T23:59:59Z",
            },
        },
    }


def place(uri: str, label: str, *, parent: str | None = None, wkt: str | None = None) -> dict:
    record: dict[str, Any] = {
        "@context": CONTEXT,
        "id": uri,
        "type": "Place",
        "_label": label,
        "identified_by": [name(label)],
    }
    if parent is not None:
        record["part_of"] = [{"id": parent, "type": "Place"}]
    if wkt is not None:
        record["defined_by"] = wkt
    return record


def write_jsonl(path: Path, *lines: dict[str, Any] | str) -> Path:
    """Write records (or raw text lines) to ``path``, one per line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines)
    )
    return path


@dataclass
class FakeGraphStore:
    """QLever for sidecar loads: records updates, answers queries (``answer``), can fail.

    ``fail_update`` refuses the updates it selects; ``down`` refuses every request.
    """

    answer: Callable[[str], tuple[list[str], list[list[str | None]]]] = lambda query: ([], [])
    updates: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    fail_update: Callable[[str], bool] = lambda update: False
    down: bool = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(500, text="down")
        form = parse_qs(request.content.decode())
        if "update" in form:
            update = form["update"][0]
            if self.fail_update(update):
                return httpx.Response(500, text="update refused")
            self.updates.append(update)
            return httpx.Response(200, json={"status": "OK"})
        query = form["query"][0]
        self.queries.append(query)
        selected, rows = self.answer(query)
        return httpx.Response(200, json={"status": "OK", "selected": selected, "res": rows})

    def client(self) -> QLeverClient:
        return QLeverClient(
            QLEVER_URL, http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        )

    def drops(self) -> list[str]:
        return [u.split("<", 1)[1].split(">", 1)[0] for u in self.updates if u.startswith("DROP")]

    def inserted_graphs(self) -> list[str]:
        return [
            u.split("GRAPH <", 1)[1].split(">", 1)[0] for u in self.updates if "INSERT DATA" in u
        ]


@pytest.fixture
def graph_store() -> FakeGraphStore:
    return FakeGraphStore()


@pytest.fixture
def sidecar_settings(db_url: str, tmp_path: Path) -> Settings:
    """Settings on the test database with ``sidecar_dir`` in the test's temporary directory."""
    return make_settings(db_url, sidecar_dir=tmp_path / "sidecars")


async def empty_sidecars(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            delete(EntityLabel).where(EntityLabel.source.in_(SIDECAR_DATASET_IDS))
        )
        await session.execute(delete(SidecarDataset))
        await session.execute(text("SELECT pg_advisory_unlock_all()"))
        await session.commit()


@pytest.fixture
async def clean_sidecars(db_engine: AsyncEngine) -> AsyncIterator[None]:
    """No sidecar dataset rows or sidecar labels before and after the test."""
    await empty_sidecars(db_engine)
    try:
        yield
    finally:
        await empty_sidecars(db_engine)


async def label_row(engine: AsyncEngine, uri: str) -> EntityLabel | None:
    async with AsyncSession(engine) as session:
        return await session.get(EntityLabel, uri)


async def dataset(engine: AsyncEngine, dataset_id: str) -> SidecarDataset | None:
    async with AsyncSession(engine) as session:
        return await session.get(SidecarDataset, dataset_id)
