"""Publish requires the validated draft state (issue #214; contract 1.10b §5 tests 8-14).

A publish request names, in ``draft_states``, the state of every bundle member's draft that the
caller validated (the ``draft_states`` of ``POST /api/records/{id}/draft/validate``). Without it
the answer is 428 ``LAE-PUB-008`` before anything is read; with another state than publish's own
snapshots it is 409 ``LAE-PUB-004``, before any answer about violations or warnings.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from pycrdt import Doc
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.auth import CurrentUser
from lae.crdt.client import CrdtWsClient
from lae.db.models import UserKind
from lae.projection import ops
from lae.publish import errors
from lae.publish.service import DraftState
from lae.publish.service import publish as publish_service
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    OMIT,
    SPACED_IRI,
    WARNING_PATH,
    Caller,
    Network,
    Served,
    caller,
    edit,
    new_draft,
    open_draft,
    painting,
    person,
    person_with_warning,
    publish,
    stored,
    validate,
    validated_states,
)
from tests.publish.test_concurrency import fingerprint, names

UNTOUCHED = (0, 0, 0, 1, 0)
"""Row counts of a never-published record with a fresh draft: only the ``crdt_drafts`` row."""

EDITED = (0, 0, 0, 1, 1)
"""The same after one edit: one ``crdt_updates`` row."""


def add_name(content: str) -> Callable[[Doc[Any]], object]:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def outcome(response: httpx.Response) -> tuple[int, str | None]:
    return response.status_code, response.json().get("code")


class CountingSnapshots(Network):
    """The network, counting the snapshot RPCs that reach ``crdt-ws``."""

    def __init__(self, inner: Network) -> None:
        super().__init__(inner.crdt_app)
        self.snapshots = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/snapshot"):
            self.snapshots += 1
        return await super().handle_async_request(request)


# -- 8: no state, no publish --------------------------------------------------------------------


async def test_publish_without_a_validated_state_is_refused(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    before = fingerprint(await stored(db_engine, record_id))
    counting = CountingSnapshots(network)
    served.app.state.http_client._transport = counting

    for draft_states in (OMIT, None):
        response = await publish(served, editor, record_id, draft_states=draft_states)
        assert response.status_code == 428
        assert response.json() == {
            "code": errors.DRAFT_STATE_MISSING,
            "path": f"/api/records/{record_id}/publish",
            "params": {},
        }
    assert counting.snapshots == 0, "nothing is read before the state is required"
    assert fingerprint(await stored(db_engine, record_id)) == before

    # Permission first: a Collaborator without the field is 403, not 428.
    collaborator = await caller(db_engine, "Collaborator")
    forbidden = await publish(served, collaborator, record_id, draft_states=OMIT)
    assert outcome(forbidden) == (403, "LAE-AUTH-001")

    # The service requires it of every caller, and reads nothing first either.
    def nothing_is_read(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("read before the state was required")

    principal = CurrentUser(
        id=editor.id,
        display_name="E",
        kind=UserKind.HUMAN,
        roles=frozenset({"Editor"}),
        permissions=frozenset({"edit_draft", "publish"}),
        via="token",
    )
    with pytest.raises(errors.PublishError) as raised:
        await publish_service(
            record_id,
            principal,
            "",
            [],
            draft_states=None,
            sessions=cast(Any, nothing_is_read),
            crdt=cast(CrdtWsClient, None),
            settings=served.app.state.settings,
        )
    assert (raised.value.status_code, raised.value.code) == (428, errors.DRAFT_STATE_MISSING)
    assert counting.snapshots == 0
    assert fingerprint(await stored(db_engine, record_id)) == before


# -- 9: the validated state publishes -----------------------------------------------------------


async def test_publish_with_the_validated_state_publishes(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    states = await validated_states(served, editor, record_id)

    response = await publish(served, editor, record_id, draft_states=states)

    assert response.status_code == 200, response.text
    assert response.json()["version"] == 1
    assert response.json()["published"] == [str(record_id)]


# -- 10-12, 14: a draft that moved since validate -----------------------------------------------


async def test_an_edit_between_validate_and_publish_refuses_the_publish(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    old = await validated_states(served, editor, record_id)
    await edit(network, record_id, editor.id, add_name("Lovelace"))
    before = fingerprint(await stored(db_engine, record_id))

    refused = await publish(served, editor, record_id, draft_states=old)

    assert outcome(refused) == (409, errors.DRAFT_CHANGED)
    assert refused.json()["params"] == {"id": str(record_id)}
    after = await stored(db_engine, record_id)
    assert fingerprint(after) == before and after.counts == EDITED
    assert names((await network.rooms.snapshot(record_id)).jsonld) == ["Ada", "Lovelace"]

    new = await validated_states(served, editor, record_id)
    assert new != old
    published = await publish(served, editor, record_id, draft_states=new)
    assert published.status_code == 200, published.text
    final = await stored(db_engine, record_id)
    assert final.record is not None and names(final.record.data) == ["Ada", "Lovelace"]


def replace_classification(uri: str) -> Callable[[Doc[Any]], object]:
    """Replace the only ``classified_as`` reference with one to ``uri``."""

    def change(doc: Doc[Any]) -> None:
        ((key, _),) = ops.list_entries(doc, "classified_as")
        ops.remove_entry(doc, "classified_as", key)
        ops.add_reference(doc, "classified_as", uri, "Type", label="y")

    return change


async def test_a_different_warning_at_an_accepted_position_is_not_published_unseen(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """The hole of Step 1.10 item 1: same code, same path, another warning."""
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person_with_warning())
    validated = (await validate(served, editor, record_id)).json()
    (seen,) = validated["items"]
    assert (seen["code"], seen["path"], seen["params"]["original"]) == (
        "LAE-RDF-006",
        WARNING_PATH,
        SPACED_IRI,
    )
    other = "https://commons.example.org/wiki/File:Another Portrait.jpg"
    await edit(network, record_id, editor.id, replace_classification(other))
    now = (await validate(served, editor, record_id)).json()
    (unseen,) = now["items"]
    assert (unseen["code"], unseen["path"], unseen["params"]["original"]) == (
        "LAE-RDF-006",
        WARNING_PATH,
        other,
    )
    before = fingerprint(await stored(db_engine, record_id))

    refused = await publish(
        served,
        editor,
        record_id,
        {"code": "LAE-RDF-006", "path": WARNING_PATH},
        draft_states=validated["draft_states"],
    )

    assert outcome(refused) == (409, errors.DRAFT_CHANGED)
    assert refused.json()["params"] == {"id": str(record_id)}
    after = await stored(db_engine, record_id)
    assert fingerprint(after) == before
    assert after.record is not None and after.record.version == 0


async def bundle(served: Served, editor: Caller) -> tuple[UUID, UUID, str]:
    """A painting with a never-published maker: ``(object_id, maker_id, maker_uri)``."""
    maker_id, maker_uri = await new_draft(served, editor, "Person", person("Ada"))
    object_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    return object_id, maker_id, maker_uri


async def test_an_edit_of_a_stub_between_validate_and_publish_refuses_the_whole_bundle(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    object_id, maker_id, _ = await bundle(served, editor)
    states = await validated_states(served, editor, object_id)
    assert {state["record_id"] for state in states} == {str(object_id), str(maker_id)}
    await edit(network, maker_id, editor.id, add_name("Lovelace"))
    before = [fingerprint(await stored(db_engine, member)) for member in (object_id, maker_id)]

    refused = await publish(served, editor, object_id, NO_PRIMARY_NAME, draft_states=states)

    assert outcome(refused) == (409, errors.DRAFT_CHANGED)
    assert refused.json()["params"] == {"id": str(maker_id)}
    assert [fingerprint(await stored(db_engine, m)) for m in (object_id, maker_id)] == before
    for member in (object_id, maker_id):
        after = await stored(db_engine, member)
        assert after.record is not None and after.record.version == 0


async def test_a_changed_draft_is_reported_as_changed_before_its_violations(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    states = await validated_states(served, editor, record_id)
    await edit(network, record_id, editor.id, add_name(""))  # LAE-RULE-003, a violation
    assert (await validate(served, editor, record_id)).json()["ok"] is False

    refused = await publish(served, editor, record_id, draft_states=states)

    assert outcome(refused) == (409, errors.DRAFT_CHANGED)
    assert (await stored(db_engine, record_id)).counts == EDITED


# -- 13: a state of another bundle --------------------------------------------------------------


async def a_member_missing(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    object_id, maker_id, _ = await bundle(served, editor)
    states = await validated_states(served, editor, object_id)
    given = [state for state in states if state["record_id"] != str(maker_id)]
    return object_id, given, maker_id, [object_id, maker_id]


async def an_extra_record(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    extra_id, _ = await new_draft(served, editor, "Person", person("Charles"))
    given = [
        *await validated_states(served, editor, record_id),
        *await validated_states(served, editor, extra_id),
    ]
    return record_id, given, extra_id, [record_id, extra_id]


async def a_stub_published_since(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    object_id, maker_id, _ = await bundle(served, editor)
    given = await validated_states(served, editor, object_id)
    someone = await caller(engine)
    published = await publish(served, someone, maker_id)
    assert published.status_code == 200, published.text
    return object_id, given, maker_id, [object_id]


async def a_draft_discarded_and_reopened(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    record_id, _ = await new_draft(served, editor, "Person", person("Ada"))
    assert (await publish(served, editor, record_id)).status_code == 200
    await open_draft(network, record_id)
    given = await validated_states(served, editor, record_id)
    await network.rooms.close(record_id, discard=True)
    await open_draft(network, record_id)
    (now,) = await validated_states(served, editor, record_id)
    (then,) = given
    assert now["draft_epoch"] == then["draft_epoch"] + 1 and now["last_update_id"] == 0
    return record_id, given, record_id, [record_id]


async def a_duplicated_entry(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    object_id, maker_id, _ = await bundle(served, editor)
    states = await validated_states(served, editor, object_id)
    duplicated = next(state for state in states if state["record_id"] == str(maker_id))
    return object_id, [*states, duplicated], maker_id, [object_id, maker_id]


async def an_empty_list(
    served: Served, network: Network, editor: Caller, engine: AsyncEngine
) -> tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]:
    object_id, maker_id, _ = await bundle(served, editor)
    return object_id, [], object_id, [object_id, maker_id]


OTHER_BUNDLES: dict[
    str,
    Callable[
        [Served, Network, Caller, AsyncEngine],
        Awaitable[tuple[UUID, list[dict[str, Any]], UUID, list[UUID]]],
    ],
] = {
    "a member missing": a_member_missing,
    "an extra record": an_extra_record,
    "a stub published since": a_stub_published_since,
    "a draft discarded and reopened": a_draft_discarded_and_reopened,
    "a duplicated entry": a_duplicated_entry,
    "an empty list": an_empty_list,
}


@pytest.mark.parametrize("case", list(OTHER_BUNDLES))
async def test_a_state_that_names_another_bundle_is_refused(
    case: str, served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """``(record, given, named, watched)``: the publish of ``record`` with ``given`` names
    ``named``; nothing of ``watched`` is written."""
    editor = await caller(db_engine)
    record_id, given, named, watched = await OTHER_BUNDLES[case](served, network, editor, db_engine)
    before = [fingerprint(await stored(db_engine, member)) for member in watched]

    refused = await publish(served, editor, record_id, NO_PRIMARY_NAME, draft_states=given)

    assert outcome(refused) == (409, errors.DRAFT_CHANGED), refused.text
    assert refused.json()["params"] == {"id": str(named)}
    assert [fingerprint(await stored(db_engine, member)) for member in watched] == before


def test_a_state_is_three_fields() -> None:
    """The body field a client copies back: exactly validate's entries (no extra field)."""
    assert set(DraftState.model_fields) == {"record_id", "draft_epoch", "last_update_id"}
