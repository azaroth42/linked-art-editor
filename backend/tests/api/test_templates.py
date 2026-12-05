"""Record cloning and starter templates: ``lae.api.templates`` (Phase 2 Step 2.10).

Verify: a clone has no ``/node/`` IRI in common with its source and no accession number.

Each record is created through ``POST /api/records``'s own code, so these tests check what is
new (the content, the order of a composite's records, the refusals) and that the draft was
opened and can be read and published like any other.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.templates import TEMPLATE_CODES
from lae.db.models import CrdtDraft, Record, RecordStatus
from lae.ids import NODE_PATH, is_internal_node_iri
from lae.profiles.templates import load_templates
from lae.projection import assign_node_iris
from tests.api.conftest import (
    BASE_URI,
    CONTEXT_URL,
    PRIMARY_NAME,
    auth_headers,
    id_of,
    insert_draft,
    insert_record,
    new_uri,
    node_prefix,
)
from tests.auth.conftest import Served
from tests.publish.conftest import caller, publish
from tests.vocab.conftest import empty, registry  # noqa: F401  (fixtures)

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"

AAT = "http://vocab.getty.edu/aat/"
ACCESSION = {"id": f"{AAT}300312355", "type": "Type", "_label": "Accession Number"}
SYSTEM_NUMBER = {"id": f"{AAT}300435704", "type": "Type", "_label": "System Number"}
LOCAL_NUMBER = {"id": f"{AAT}300404621", "type": "Type", "_label": "Local Number"}


def node_ids(value: Any) -> set[str]:
    """Every ``id`` in ``value`` that is an internal node IRI of a local record."""
    found: set[str] = set()
    if isinstance(value, dict):
        if is_internal_node_iri(value.get("id"), base_uri=BASE_URI):
            found.add(value["id"])
        for child in value.values():
            found |= node_ids(child)
    elif isinstance(value, list):
        for child in value:
            found |= node_ids(child)
    return found


def identifier_types(data: dict[str, Any]) -> list[str]:
    return [
        concept["id"]
        for entry in data.get("identified_by", [])
        if entry.get("type") == "Identifier"
        for concept in entry.get("classified_as", [])
    ]


def published_object(uri: str) -> dict[str, Any]:
    """A published-looking object with three identifiers and a few nodes, node IRIs assigned."""
    data = {
        "@context": CONTEXT_URL,
        "id": uri,
        "type": "HumanMadeObject",
        "_label": "The Harbour",
        "identified_by": [
            {"type": "Name", "content": "The Harbour", "classified_as": [PRIMARY_NAME]},
            {"type": "Identifier", "content": "1961.18.34", "classified_as": [ACCESSION]},
            {"type": "Identifier", "content": "12507", "classified_as": [SYSTEM_NUMBER]},
            {"type": "Identifier", "content": "A-7", "classified_as": [LOCAL_NUMBER]},
        ],
        "produced_by": {
            "type": "Production",
            "part": [{"type": "Production", "classified_as": [{"id": f"{AAT}300025103"}]}],
        },
        "equivalent": [{"id": "https://elsewhere.example/thing/1", "type": "HumanMadeObject"}],
    }
    return assign_node_iris(data, uri)


async def stored(engine: AsyncEngine, record_id: UUID) -> Record:
    async with AsyncSession(engine) as session:
        record = await session.get(Record, record_id)
        assert record is not None
        return record


async def has_draft(engine: AsyncEngine, record_id: UUID) -> bool:
    async with AsyncSession(engine) as session:
        found = await session.scalar(select(CrdtDraft).where(CrdtDraft.record_id == record_id))
        return found is not None


def test_template_codes_have_english_messages() -> None:
    messages: dict[str, str] = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-TPL-")} == set(TEMPLATE_CODES)


# --- POST /api/records/{id}/clone ----------------------------------------------------------------


@pytest.mark.usefixtures("registry")
async def test_a_clone_shares_no_node_iri_with_its_source_and_has_no_accession_number(
    served: Served, db_engine: AsyncEngine
) -> None:
    source = await insert_record(db_engine, published_object(new_uri()))
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(f"/api/records/{source.id}/clone", headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"id", "uri", "draft_epoch"}
    assert response.headers["location"] == f"/api/records/{body['id']}"

    clone = await stored(db_engine, id_of(body["uri"]))
    assert (clone.version, clone.status, clone.type) == (0, RecordStatus.ACTIVE, source.type)
    data = clone.data
    assert (data["id"], data["@context"], data["_label"]) == (
        body["uri"],
        CONTEXT_URL,
        "The Harbour",
    )
    # No /node/ IRI in common with the source; every node of the clone is in its own namespace.
    assert node_ids(source.data) and node_ids(data)
    assert not node_ids(source.data) & node_ids(data)
    assert all(node.startswith(node_prefix(body["uri"])) for node in node_ids(data))
    assert source.uri + NODE_PATH not in json.dumps(data)
    # No accession number and no system number (both `unique` in the seed); the rest is kept.
    assert identifier_types(data) == [LOCAL_NUMBER["id"]]
    assert data["produced_by"]["part"][0]["classified_as"] == [{"id": f"{AAT}300025103"}]
    assert "equivalent" not in data
    # The draft was opened, so the clone can be read at once; the source is as it was.
    assert await has_draft(db_engine, clone.id)
    read = await served.client.get(f"/api/records/{body['id']}", headers=headers)
    assert read.status_code == 200
    assert (await stored(db_engine, source.id)).data == source.data


@pytest.mark.usefixtures("empty")
async def test_without_the_registry_a_clone_keeps_every_identifier(
    served: Served, db_engine: AsyncEngine
) -> None:
    """The ``unique`` flags are read from ``vocabulary_terms``: a database without the seed has
    none, so no identifier is removed."""
    source = await insert_record(db_engine, published_object(new_uri()))
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(f"/api/records/{source.id}/clone", headers=headers)
    assert response.status_code == 201, response.text
    data = (await stored(db_engine, id_of(response.json()["uri"]))).data
    assert len(identifier_types(data)) == 3
    assert not node_ids(source.data) & node_ids(data)


async def test_clone_refusals(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")

    async def clone(record_id: UUID) -> Any:
        return await served.client.post(f"/api/records/{record_id}/clone", headers=headers)

    unknown = await clone(uuid7())
    assert (unknown.status_code, unknown.json()["code"]) == (404, "LAE-REC-001")

    draft_only = await insert_record(db_engine, published_object(new_uri()), version=0)
    await insert_draft(db_engine, draft_only.id)
    never = await clone(draft_only.id)
    assert (never.status_code, never.json()["code"]) == (404, "LAE-REC-001")

    deleted = await insert_record(
        db_engine, published_object(new_uri()), status=RecordStatus.DELETED
    )
    gone = await clone(deleted.id)
    assert (gone.status_code, gone.json()["code"]) == (410, "LAE-REC-002")

    target = await insert_record(db_engine, published_object(new_uri()))
    merged = await insert_record(
        db_engine, published_object(new_uri()), status=RecordStatus.MERGED, merged_into=target.id
    )
    moved = await clone(merged.id)
    assert moved.status_code == 409
    assert moved.json()["code"] == "LAE-REC-010"
    assert moved.json()["params"] == {"merged_into": target.uri}
    assert "location" not in moved.headers

    viewer = await auth_headers(db_engine, "Viewer")
    refused = await served.client.post(f"/api/records/{target.id}/clone", headers=viewer)
    assert (refused.status_code, refused.json()["code"]) == (403, "LAE-AUTH-001")


# --- GET /api/templates --------------------------------------------------------------------------


async def test_list_templates(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.get("/api/templates", headers=headers)
    assert response.status_code == 200
    listed = response.json()
    assert [t["name"] for t in listed] == sorted(load_templates())
    composite = next(t for t in listed if t["name"] == "HumanMadeObject-with-visual-item")
    assert composite["class"] == "HumanMadeObject"
    assert composite["classes"] == ["VisualItem", "HumanMadeObject"]
    assert composite["label"]["en"] and composite["description"]["en"]

    of_class = await served.client.get(
        "/api/templates", params={"class": "HumanMadeObject"}, headers=headers
    )
    assert [t["name"] for t in of_class.json()] == [
        t["name"] for t in listed if t["class"] == "HumanMadeObject"
    ]
    none = await served.client.get("/api/templates", params={"class": "Place"}, headers=headers)
    assert none.json() == []

    viewer = await auth_headers(db_engine, "Viewer")
    refused = await served.client.get("/api/templates", headers=viewer)
    assert refused.status_code == 403
    unsigned = await served.client.get("/api/templates")
    assert unsigned.status_code == 401


# --- POST /api/records/from-template/{name} ------------------------------------------------------


async def test_create_from_a_template(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(
        "/api/records/from-template/HumanMadeObject-painting",
        json={"title": "The Harbour"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["records"]) == 1
    assert {k: body[k] for k in ("id", "uri", "draft_epoch")} == body["records"][0]
    assert response.headers["location"] == f"/api/records/{body['id']}"
    record = await stored(db_engine, UUID(body["id"]))
    data = record.data
    assert (record.type, record.version, data["_label"]) == ("HumanMadeObject", 0, "The Harbour")
    (template,) = load_templates()["HumanMadeObject-painting"].records
    assert data["made_of"] == template["made_of"]
    assert [d["assigned_by"][0]["classified_as"] for d in data["dimension"]] == [
        d["assigned_by"][0]["classified_as"] for d in template["dimension"]
    ]
    assert [n.get("content") for n in data["identified_by"]] == ["The Harbour", ""]
    nodes = node_ids(data)
    assert len(nodes) == 8  # name, identifier, production, part, 2 dimensions, 2 assignments
    assert all(node.startswith(node_prefix(body["uri"])) for node in nodes)
    assert await has_draft(db_engine, record.id)

    untitled = await served.client.post(
        "/api/records/from-template/HumanMadeObject-print", headers=headers
    )
    assert untitled.status_code == 201, untitled.text
    print_data = (await stored(db_engine, UUID(untitled.json()["id"]))).data
    assert "_label" not in print_data
    assert print_data["identified_by"][0]["content"] == ""


async def test_create_from_an_unknown_template(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post("/api/records/from-template/Person-nobody", headers=headers)
    assert response.status_code == 404
    assert response.json()["code"] == "LAE-TPL-001"
    assert response.json()["params"] == {"name": "Person-nobody"}
    viewer = await auth_headers(db_engine, "Viewer")
    refused = await served.client.post(
        "/api/records/from-template/HumanMadeObject-painting", headers=viewer
    )
    assert refused.status_code == 403


COMPOSITE = {
    "label": {"en": "Object and its visual content"},
    "records": [
        {
            "type": "VisualItem",
            "identified_by": [{"type": "Name", "content": "", "classified_as": [PRIMARY_NAME]}],
        },
        {
            "type": "HumanMadeObject",
            "identified_by": [{"type": "Name", "content": "", "classified_as": [PRIMARY_NAME]}],
            "shows": [{"id": "lae-template:0", "type": "VisualItem"}],
        },
    ],
}
"""The shipped composite without the accession number the cataloguer has to fill in, so that it
can be published as it is created."""


async def test_a_composite_template_publishes_as_one_bundle(
    served: Served, db_engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "HumanMadeObject-with-picture.json").write_text(json.dumps(COMPOSITE))
    templates = load_templates(tmp_path)
    monkeypatch.setattr("lae.api.templates.load_templates", lambda: templates)
    who = await caller(db_engine, "Editor")
    response = await served.client.post(
        "/api/records/from-template/HumanMadeObject-with-picture",
        json={"title": "The Harbour"},
        headers=who.headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    visual, opened = body["records"]
    assert opened["id"] == body["id"]
    visual_data = (await stored(db_engine, UUID(visual["id"]))).data
    object_data = (await stored(db_engine, UUID(opened["id"]))).data
    assert visual_data["type"] == "VisualItem" and visual_data["_label"] == "The Harbour"
    assert object_data["shows"] == [{"id": visual["uri"], "type": "VisualItem"}]

    published = await publish(served, who, UUID(opened["id"]))
    assert published.status_code == 200, published.text
    assert published.json()["published"] == [opened["id"], visual["id"]]
    for record_id in (opened["id"], visual["id"]):
        assert (await stored(db_engine, UUID(record_id))).version == 1
