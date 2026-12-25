"""``/api/admin/sidecars`` (Step 2.14): list, load (upload or server path) and unload.

The application runs in-process with QLever played by ``FakeGraphStore``; a load answers 202 and
runs as a background task, which the in-process transport finishes before the call returns.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.api.sidecars import STATUS_OF
from lae.sidecar.datasets import (
    INVALID_VERSION,
    SIDECAR_CODES,
    SOURCE_REQUIRED,
    SOURCE_UNREADABLE,
    UNKNOWN_DATASET,
    VERSION_ACTIVE,
    version_graph,
)
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served, serve_app
from tests.sidecar.conftest import (
    QLEVER_URL,
    TGN,
    FakeGraphStore,
    label_row,
    place,
    write_jsonl,
)

pytestmark = pytest.mark.usefixtures("clean_sidecars")

BASE = "/api/admin/sidecars"


@pytest.fixture
def sidecar_dir(tmp_path: Path) -> Path:
    return tmp_path / "sidecars"


@pytest.fixture
async def served(
    db_url: str, sidecar_dir: Path, graph_store: FakeGraphStore
) -> AsyncIterator[Served]:
    async with serve_app(
        db_url,
        sidecar_dir=sidecar_dir,
        qlever_url=QLEVER_URL,
        http_transport=httpx.MockTransport(graph_store.handle),
    ) as running:
        yield running


@pytest.fixture
async def admin(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "System Admin", "manage_system")


@pytest.fixture
async def editor(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Editor", "edit_draft", "publish")


def amsterdam() -> str:
    return json.dumps(place(f"{TGN}7006952", "Amsterdam")) + "\n"


def test_every_code_has_a_status_and_a_message() -> None:
    assert set(STATUS_OF) == set(SIDECAR_CODES)
    errors = json.loads(
        (Path(__file__).parents[3] / "frontend/public/locales/en/errors.json").read_text()
    )
    assert all(code in errors for code in SIDECAR_CODES)


async def test_the_endpoints_need_manage_system(served: Served, editor: dict[str, str]) -> None:
    assert (await served.client.get(BASE)).status_code == 401
    assert (await served.client.get(BASE, headers=editor)).status_code == 403
    load = await served.client.post(
        f"{BASE}/tgn/load", data={"version": "v1", "path": "x"}, headers=editor
    )
    assert load.status_code == 403
    assert (await served.client.post(f"{BASE}/tgn/unload", headers=editor)).status_code == 403


async def test_an_upload_is_loaded_then_unloaded(
    served: Served,
    admin: dict[str, str],
    db_engine: AsyncEngine,
    graph_store: FakeGraphStore,
    sidecar_dir: Path,
) -> None:
    listed = await served.client.get(BASE, headers=admin)
    assert listed.status_code == 200
    assert [item["status"] for item in listed.json()] == ["unloaded"] * 5

    response = await served.client.post(
        f"{BASE}/tgn/load",
        data={"version": "2026-12"},
        files={"file": ("tgn.jsonl", amsterdam(), "application/x-ndjson")},
        headers=admin,
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "loading"
    assert len(list((sidecar_dir / "tgn" / "uploads").glob("2026-12-*.jsonl"))) == 1

    tgn = (await served.client.get(BASE, headers=admin)).json()[2]
    assert (tgn["id"], tgn["status"], tgn["version"], tgn["entity_count"]) == (
        "tgn",
        "active",
        "2026-12",
        1,
    )
    assert tgn["graph_iri"] == version_graph("tgn", "2026-12")
    assert tgn["manifest"]["graph_built"] is True
    assert version_graph("tgn", "2026-12") in graph_store.inserted_graphs()
    assert await label_row(db_engine, f"{TGN}7006952") is not None

    again = await served.client.post(
        f"{BASE}/tgn/load",
        data={"version": "2026-12"},
        files={"file": ("tgn.jsonl", amsterdam(), "application/x-ndjson")},
        headers=admin,
    )
    assert again.status_code == 409 and again.json()["code"] == VERSION_ACTIVE
    # The refused upload is not kept.
    assert len(list((sidecar_dir / "tgn" / "uploads").glob("2026-12-*.jsonl"))) == 1

    unloaded = await served.client.post(f"{BASE}/tgn/unload", headers=admin)
    assert unloaded.status_code == 200
    assert unloaded.json()["status"] == "unloaded"
    assert graph_store.updates[-1] == f"DROP SILENT GRAPH <{version_graph('tgn', '2026-12')}>"
    assert await label_row(db_engine, f"{TGN}7006952") is None


async def test_a_load_and_an_unload_hold_no_connection_of_the_pool(
    served: Served, admin: dict[str, str], graph_store: FakeGraphStore
) -> None:
    """They have a connection of their own; the one that authenticated the caller went back
    (issue #357). A load runs after the response, before the request's session is closed."""
    pool = served.app.state.engine.sync_engine.pool
    in_use: list[int] = []

    def note(_: str) -> bool:
        in_use.append(pool.checkedout())
        return False

    graph_store.fail_update = note
    for action, form in (("load", {"version": "2026-12"}), ("unload", {})):
        in_use.clear()
        response = await served.client.post(
            f"{BASE}/tgn/{action}",
            data=form,
            files={"file": ("tgn.jsonl", amsterdam(), "application/x-ndjson")} if form else None,
            headers=admin,
        )
        assert response.status_code in (200, 202), response.text
        assert in_use and set(in_use) == {0}, action


async def test_a_server_path_must_be_inside_the_sidecar_directory(
    served: Served, admin: dict[str, str], sidecar_dir: Path, tmp_path: Path
) -> None:
    outside = write_jsonl(tmp_path / "outside.jsonl", place(f"{TGN}1", "Out"))
    response = await served.client.post(
        f"{BASE}/tgn/load", data={"version": "v1", "path": str(outside)}, headers=admin
    )
    assert response.status_code == 422 and response.json()["code"] == SOURCE_UNREADABLE

    escape = await served.client.post(
        f"{BASE}/tgn/load", data={"version": "v1", "path": "tgn/../../outside.jsonl"}, headers=admin
    )
    assert escape.status_code == 422 and escape.json()["code"] == SOURCE_UNREADABLE

    write_jsonl(sidecar_dir / "tgn" / "raw" / "tgn.jsonl", place(f"{TGN}1", "In"))
    inside = await served.client.post(
        f"{BASE}/tgn/load", data={"version": "v1", "path": "tgn/raw/tgn.jsonl"}, headers=admin
    )
    assert inside.status_code == 202, inside.text
    listed = (await served.client.get(BASE, headers=admin)).json()
    assert listed[2]["status"] == "active" and listed[2]["entity_count"] == 1


async def test_bad_requests_get_their_codes(served: Served, admin: dict[str, str]) -> None:
    unknown = await served.client.post(
        f"{BASE}/viaf/load", data={"version": "v1", "path": "x"}, headers=admin
    )
    assert unknown.status_code == 404 and unknown.json()["code"] == UNKNOWN_DATASET
    assert (await served.client.post(f"{BASE}/viaf/unload", headers=admin)).status_code == 404

    version = await served.client.post(
        f"{BASE}/tgn/load", data={"version": "a/b", "path": "x"}, headers=admin
    )
    assert version.status_code == 422 and version.json()["code"] == INVALID_VERSION

    neither = await served.client.post(f"{BASE}/tgn/load", data={"version": "v1"}, headers=admin)
    assert neither.status_code == 422 and neither.json()["code"] == SOURCE_REQUIRED
    both = await served.client.post(
        f"{BASE}/tgn/load",
        data={"version": "v1", "path": "x"},
        files={"file": ("tgn.jsonl", amsterdam(), "application/x-ndjson")},
        headers=admin,
    )
    assert both.status_code == 422 and both.json()["code"] == SOURCE_REQUIRED


async def test_a_failed_background_load_is_recorded_on_the_row(
    served: Served, admin: dict[str, str]
) -> None:
    response = await served.client.post(
        f"{BASE}/wikidata/load",
        data={"version": "v1"},
        files={"file": ("wd.jsonl", "nothing here\n", "application/x-ndjson")},
        headers=admin,
    )
    assert response.status_code == 202
    wikidata = (await served.client.get(BASE, headers=admin)).json()[3]
    assert wikidata["status"] == "failed"
    assert wikidata["manifest"]["last_failure"]["code"] == "LAE-SIDECAR-007"
