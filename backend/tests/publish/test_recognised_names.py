"""Records whose languages and types are records here (contract 1.19c §2.3; §7.2 items 1 and 9):
what drafts, publishing and the card make of their names, through ``api`` and ``crdt-ws``."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import lae.crdt.rooms as rooms_module
from tests.auth.conftest import Served
from tests.autocomplete.support import found_uris, set_state
from tests.publish.conftest import (
    Caller,
    Network,
    caller,
    edit,
    id_of,
    new_draft,
    open_draft,
    publish,
    stored,
)
from tests.publish.test_publish import add_name
from tests.search.conftest import word

AAT = "vocab.getty.edu/aat/"


async def concept(
    served: Served, who: Caller, record_type: str, name: str, address: str | None
) -> tuple[UUID, str]:
    """A never-published concept that names ``address`` as its equivalent."""
    named = [] if address is None else [{"id": address, "type": record_type, "_label": "x"}]
    template = {"identified_by": [{"type": "Name", "content": name}], "equivalent": named}
    return await new_draft(served, who, record_type, template)


async def publish_accepting(served: Served, who: Caller, record_id: UUID) -> None:
    response = await publish(served, who, record_id)
    if response.status_code == 409:
        shown = response.json()["params"]["records"]
        accepted = [
            {"code": item["code"], "path": item["path"], "record_id": member}
            for member, warnings in shown.items()
            for item in warnings
        ]
        response = await publish(served, who, record_id, *accepted)
    assert response.status_code == 200, response.text


def cole(english: str, primary: str, key: str) -> dict[str, Any]:
    """The Person of §7.2, with ``key`` in each name."""
    language = [{"id": english, "type": "Language"}]
    return {
        "identified_by": [
            {"type": "Name", "content": f"{key}, T."},
            {
                "type": "Name",
                "content": f"Thomas {key}",
                "classified_as": [{"id": primary, "type": "Type"}],
                "language": language,
            },
            {"type": "Name", "content": f"Tom {key}", "language": language},
        ]
    }


async def label_of(engine: AsyncEngine, uri: str) -> tuple[dict[str, str], str]:
    row = (await stored(engine, id_of(uri))).label
    assert row is not None
    return row.labels, row.default_label


async def test_a_record_is_labelled_by_what_its_concepts_stand_for(
    served: Served, network: Network, db_engine: AsyncEngine, db_url: str
) -> None:
    editor = await caller(db_engine)
    await set_state(db_url)
    english_id, english = await concept(
        served, editor, "Language", "English", f"http://{AAT}300388277"
    )
    primary_id, primary = await concept(
        served, editor, "Type", "Preferred Terms", f"https://{AAT}300404670"
    )
    key = word()
    before_id, _ = await new_draft(served, editor, "Person", cole(english, primary, key))
    # Nothing published says what the two stand for: the first name.
    assert (await network.rooms.snapshot(before_id)).jsonld["_label"] == f"{key}, T."
    for record_id in (english_id, primary_id):
        await publish_accepting(served, editor, record_id)
    assert (await network.rooms.snapshot(before_id)).jsonld["_label"] == f"Thomas {key}"

    # A record made now has the label from the start, and publishing stores it.
    record_id, uri = await new_draft(served, editor, "Person", cole(english, primary, key))
    record = (await stored(db_engine, record_id)).record
    assert record is not None and record.data["_label"] == f"Thomas {key}"
    await publish_accepting(served, editor, record_id)
    assert await label_of(db_engine, uri) == ({"en": f"Thomas {key}"}, f"Thomas {key}")
    record = (await stored(db_engine, record_id)).record
    assert record is not None and record.data["_label"] == f"Thomas {key}"
    # The document still says what was entered.
    named = record.data["identified_by"][1]
    assert [entry["id"] for entry in named["language"]] == [english]
    assert "equivalent" not in named["language"][0]

    for language in ("en", "fr"):
        headers = {**editor.headers, "Accept-Language": language}
        card = await served.client.get("/api/entities/card", params={"uri": uri}, headers=headers)
        assert card.json()["label"] == f"Thomas {key}"
    # Every name still finds it.
    for query in (f"{key}, T.", f"Tom {key}", f"Thomas {key}"):
        assert uri in await found_uris(served.client, editor.headers, query)


async def test_a_bundle_counts_the_concepts_it_publishes(
    served: Served, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    _, english = await concept(served, editor, "Language", "English", f"http://{AAT}300388277")
    _, primary = await concept(served, editor, "Type", "Preferred", f"http://{AAT}300404670")
    record_id, uri = await new_draft(served, editor, "Person", cole(english, primary, "Cole"))
    await publish_accepting(served, editor, record_id)
    for member in (english, primary):
        published = (await stored(db_engine, id_of(member))).record
        assert published is not None and published.version == 1
    assert await label_of(db_engine, uri) == ({"en": "Thomas Cole"}, "Thomas Cole")


async def test_only_a_snapshot_looks_the_concepts_up(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never on the update path, nor while a room loads (§11)."""
    editor = await caller(db_engine)
    template = {"identified_by": [{"type": "Name", "content": "Ada"}]}
    record_id, _ = await new_draft(served, editor, "Person", template)
    real, calls = rooms_module.recognised_in, 0

    async def counted(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return await real(*args)

    monkeypatch.setattr(rooms_module, "recognised_in", counted)
    await network.rooms.close(record_id, discard=False)
    await open_draft(network, record_id)
    for name in ("A. Lovelace", "Augusta Ada King"):
        await edit(network, record_id, editor.id, add_name(name))
    assert calls == 0
    await network.rooms.snapshot(record_id)
    assert calls == 1
