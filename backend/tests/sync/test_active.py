"""Readers use the active index (Step 2.18, contract §5 tests 56-57; §2.6, §3.7 item 28)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import lae
from lae.app import get_app_settings
from lae.ops import health
from lae.sync import active, worker
from lae.sync.active import ACTIVE_KEY, ActiveIndex
from lae.sync.rebuild import RebuildPhase
from tests.sync.rebuild_support import BLUE_PORT, StoreClient, World

SOURCE = Path(lae.__file__).resolve().parent

ALLOWED_CLIENTS = {
    "sync/active.py": "client_for: the one constructor of live-index clients",
    "sync/qlever_client.py": "the class itself",
}
"""Files that may construct a ``QLeverClient``; ``sync/worker.py`` may too, for
``--target-url`` only (checked below)."""

ALLOWED_LEGACY_URL = {
    "settings.py": "the setting itself",
    "sync/active.py": "legacy_index: generation 0 is LAE_QLEVER_URL",
    "ops/health.py": "/health/ready falls back to it only while PostgreSQL cannot be read",
    "bootstrap/index.py": "build-index's default port (refused once a managed index exists)",
}


def test_every_live_client_comes_from_the_active_index() -> None:
    """The grep half: no ``QLeverClient(`` outside ``lae.sync.active`` (and ``--target-url``),
    and ``settings.qlever_url`` read only where the legacy index is meant."""
    constructions: list[str] = []
    legacy: list[str] = []
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(SOURCE).as_posix()
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines):
            if re.search(r"\bQLeverClient\(", line) and not line.lstrip().startswith("class "):
                if relative == "sync/worker.py":
                    context = "\n".join(lines[max(0, number - 3) : number + 1])
                    assert "args.target_url" in context, f"{relative}:{number + 1}"
                    continue
                if relative not in ALLOWED_CLIENTS:
                    constructions.append(f"{relative}:{number + 1}: {line.strip()}")
            if re.search(r"\.qlever_url\b", line) and relative not in ALLOWED_LEGACY_URL:
                stripped = line.strip()
                if not stripped.startswith(("#", '"', "'")):
                    legacy.append(f"{relative}:{number + 1}: {stripped}")
    assert constructions == []
    assert legacy == []


class Recorder:
    """``client_for`` in the readers: the port each reader asked, answering from the store."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.ports: list[int | None] = []

    def __call__(self, index: ActiveIndex, settings: Any, **_: Any) -> StoreClient:
        self.ports.append(index.port)
        assert index.port is not None
        return StoreClient(self.world.control, index.port)


@pytest.fixture
def readers(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[Recorder]:
    """The application with the world's QLever settings; every live client recorded."""
    app = world.app.app
    configured = app.state.settings.model_copy(
        update={
            "qlever_url": world.settings.qlever_url,
            "qlever_access_token": world.settings.qlever_access_token,
        }
    )
    app.dependency_overrides[get_app_settings] = lambda: configured
    recorder = Recorder(world)
    monkeypatch.setattr(active, "client_for", recorder)
    urls: list[str] = []

    async def check_qlever(client: Any, url: str) -> str:
        urls.append(url)
        return "ok"

    monkeypatch.setattr(health, "check_qlever", check_qlever)
    recorder.health_urls = urls  # type: ignore[attr-defined]
    yield recorder
    app.dependency_overrides.pop(get_app_settings, None)


async def ask_everything(world: World, record_id: Any) -> dict[str, int]:
    client = world.app.client
    headers = world.who.headers
    answers = {
        "autocomplete": await client.get(
            "/api/search/autocomplete", params={"q": "Reader"}, headers=headers
        ),
        "facets": await client.get("/api/search", params={"q": "Reader"}, headers=headers),
        "backlinks": await client.get(f"/api/records/{record_id}/backlinks", headers=headers),
        "ready": await client.get("/health/ready"),
    }
    return {name: response.status_code for name, response in answers.items()}


async def test_every_live_client_comes_from_the_active_index_after_a_swap(
    world: World, readers: Recorder
) -> None:
    """The second half of test 56: after a swap, autocomplete, backlinks, facets and
    ``/health/ready`` query green without a restart."""
    record, _ = await world.publish("Reader Reid")
    await world.sync()
    statuses = await ask_everything(world, record)
    assert set(statuses.values()) == {200}, statuses
    assert readers.ports and set(readers.ports) == {BLUE_PORT}
    assert readers.health_urls == [world.settings.qlever_url]  # type: ignore[attr-defined]
    state = await world.rebuild()
    assert state.phase == RebuildPhase.SWAPPED
    readers.ports.clear()
    readers.health_urls.clear()  # type: ignore[attr-defined]
    statuses = await ask_everything(world, record)
    assert set(statuses.values()) == {200}, statuses
    assert len(readers.ports) >= 3 and set(readers.ports) == {state.port}
    green = await world.active()
    assert readers.health_urls == [green.url]  # type: ignore[attr-defined]


async def test_an_unreadable_active_row(world: World, readers: Recorder) -> None:
    record, _ = await world.publish("Unreadable Ure")
    await world.sync()
    await world.conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb)",
        ACTIVE_KEY,
        json.dumps({"generation": "two", "url": 7}),
    )
    client = world.app.client
    headers = world.who.headers
    response = await client.get(
        "/api/search/autocomplete", params={"q": "Unreadable"}, headers=headers
    )
    assert response.status_code == 503 and response.json()["code"] == "LAE-SEARCH-003"
    response = await client.get(f"/api/records/{record}/backlinks", headers=headers)
    assert response.status_code == 503 and response.json()["code"] == "LAE-REC-008"
    response = await client.get("/health/ready")
    assert response.status_code == 503 and "qlever" in response.json()["failing"]
    assert readers.ports == []  # no reader fell back to LAE_QLEVER_URL
    # The worker refuses to start: exit 2.
    code = await worker.run(world.settings, once=True, make_client=world.make)
    assert code == worker.EXIT_CONFIG_ERROR == 2
