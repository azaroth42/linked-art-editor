"""Draft validate checks what publish checks (issue #214; contract 1.10b §5 tests 1-7).

``POST /api/records/{id}/draft/validate`` and ``POST /api/records/{id}/publish`` both build the
bundle and its diagnostics with ``lae.publish.service.check_bundle``. For one state of the drafts
and the database they report the same members and, per member, the same diagnostics in the same
order: publish's ``LAE-PUB-003`` / ``LAE-PUB-002`` ``params.records[m]`` is validate's list (or
its warnings) for ``m``. Every test publishes with the ``draft_states`` of the validate answer it
compares with, so the publish saw the drafts validate saw.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.corpus import CORPUS_DIR, corpus_files, load_record
from lae.db.models import CrdtDraft, RecordStatus
from lae.projection import ops
from lae.publish import errors, service
from lae.validation.vocab_rules import VOCAB_NOT_IN_VALUE_SET
from lae.vocab.loader import ImportSummary
from tests.api.conftest import insert_record, titled_record
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    curated_fixture,
    fresh_index_fixture,
    index_fixture,
    merged,
    published_person,
)
from tests.publish.conftest import (
    AAT,
    NO_PRIMARY_NAME,
    Caller,
    Network,
    Served,
    add_alias,
    caller,
    edit,
    id_of,
    new_draft,
    new_uri,
    painting,
    person,
    person_with_violation,
    person_with_warning,
    publish,
    stored,
    validate,
)
from tests.validation.vocab_bundles import GENDER, ref
from tests.vocab.conftest import registry  # noqa: F401  (fixture)

UNTOUCHED = (0, 0, 0, 1, 0)
"""Row counts of a never-published record with a fresh draft: only the ``crdt_drafts`` row."""


@dataclass
class Compared:
    """One validate answer and the publish that used its ``draft_states``."""

    validated: dict[str, Any]
    lists: dict[str, list[dict[str, Any]]]
    """Record id → validate's diagnostics for it (``items`` for the record, else ``stubs``)."""
    published: Any


def severity(items: list[dict[str, Any]], wanted: str) -> list[dict[str, Any]]:
    return [item for item in items if item["severity"] == wanted]


async def validate_and_publish(app: Served, who: Caller, record_id: UUID) -> Compared:
    """Validate, publish with the answer's ``draft_states`` and no accepted warning, compare.

    Publish answers 422 iff validate found a violation in some member, with each violating
    member's whole list; else 409 ``LAE-PUB-002`` iff validate found a warning, with each
    warned member's warnings; else 200. A bundle with warnings only is then published with all
    of them accepted and the same states.
    """
    validated = await validate(app, who, record_id)
    assert validated.status_code == 200, validated.text
    body = validated.json()
    lists = {str(record_id): body["items"]}
    lists.update({member: found["items"] for member, found in body["stubs"].items()})
    assert body["ok"] == (not severity(body["items"], "violation"))
    for member, found in body["stubs"].items():
        assert found["ok"] == (not severity(found["items"], "violation")), member
    assert sorted(lists) == [state["record_id"] for state in body["draft_states"]]
    assert sorted(lists) == sorted(lists, key=UUID)  # ascending record id, as UUIDs too

    response = await publish(app, who, record_id, draft_states=body["draft_states"])
    violating = {m: items for m, items in lists.items() if severity(items, "violation")}
    warned = {m: severity(items, "warning") for m, items in lists.items()}
    warned = {m: items for m, items in warned.items() if items}
    if violating:
        assert (response.status_code, response.json()["code"]) == (
            422,
            errors.VALIDATION_FAILED,
        ), response.text
        assert response.json()["params"]["records"] == violating
        return Compared(body, lists, response)
    if warned:
        assert (response.status_code, response.json()["code"]) == (
            409,
            errors.WARNINGS_NOT_ACCEPTED,
        ), response.text
        assert response.json()["params"]["records"] == warned
        accepted = [
            {"code": item["code"], "path": item["path"], "record_id": member}
            for member, items in warned.items()
            for item in items
        ]
        response = await publish(app, who, record_id, *accepted, draft_states=body["draft_states"])
    assert response.status_code == 200, response.text
    others = sorted(member for member in lists if member != str(record_id))
    assert response.json()["published"] == [str(record_id), *others]
    return Compared(body, lists, response)


# -- 1: the same diagnostics --------------------------------------------------------------------


@dataclass
class Context:
    curated: Curated
    network: Network
    engine: AsyncEngine
    editor: Caller

    @property
    def served(self) -> Served:
        return self.curated.served


async def publish_all(context: Context, record_id: UUID) -> None:
    """Publish a record, accepting whatever warnings it has."""
    await validate_and_publish(context.served, context.editor, record_id)


async def clean(context: Context) -> UUID:
    record_id, _ = await new_draft(context.served, context.editor, "Person", person())
    return record_id


async def warning_in_the_record(context: Context) -> UUID:
    record_id, _ = await new_draft(context.served, context.editor, "Person", person_with_warning())
    return record_id


async def warning_in_a_stub(context: Context) -> UUID:
    _, maker_uri = await new_draft(context.served, context.editor, "Person", person_with_warning())
    record_id, _ = await new_draft(
        context.served, context.editor, "HumanMadeObject", painting("Engine", maker_uri)
    )
    return record_id


async def violation_in_a_stub(context: Context) -> UUID:
    _, maker_uri = await new_draft(
        context.served, context.editor, "Person", person_with_violation()
    )
    record_id, _ = await new_draft(
        context.served, context.editor, "HumanMadeObject", painting("Engine", maker_uri)
    )
    return record_id


async def reference_through_an_alias(context: Context) -> UUID:
    """One alias of a published Person cited as a Place, one of a never-published Person."""
    maker_id, _ = await new_draft(context.served, context.editor, "Person", person("Ada"))
    await publish_all(context, maker_id)
    maker_alias = f"https://old.example.org/person/{maker_id}"
    await add_alias(context.engine, maker_alias, maker_id)
    stub_id, _ = await new_draft(context.served, context.editor, "Person", person_with_warning())
    stub_alias = f"https://old.example.org/person/{stub_id}"
    await add_alias(context.engine, stub_alias, stub_id)
    template = painting("Engine", maker_alias, stub_alias)
    template["produced_by"]["carried_out_by"][0]["type"] = "Place"
    record_id, _ = await new_draft(context.served, context.editor, "HumanMadeObject", template)
    return record_id


async def reference_to_a_merged_record(context: Context) -> UUID:
    """A reference to a merged Person, cited as a Place: checked against its merge end."""
    a_id, a_uri = await published_person(context.curated, context.editor, "Ada")
    b_id, _ = await published_person(context.curated, context.editor, "Augusta")
    await merged(context.curated, context.editor, a_id, b_id)
    template = painting("Engine", a_uri)
    template["produced_by"]["carried_out_by"][0]["type"] = "Place"
    record_id, _ = await new_draft(context.served, context.editor, "HumanMadeObject", template)
    return record_id


async def inline_metatype_in_a_stub(context: Context) -> UUID:
    """A Group stub types a concept as a gender, which the Person record then classifies with.

    Only the bundle-wide inline metatypes (ADR-0040) make the gender Value Set claim the
    record's ``classified_as``: an extensible binding, so a warning in the record.
    """
    concept = f"https://vocab.example.org/concept/{uuid7()}"
    _, group_uri = await new_draft(
        context.served,
        context.editor,
        "Group",
        {**person("A Society"), "classified_as": [ref(concept, GENDER)]},
    )
    template = {
        **person("Ada"),
        "classified_as": [{"id": concept, "type": "Type", "_label": "x"}],
        "member_of": [{"id": group_uri, "type": "Group", "_label": "A Society"}],
    }
    record_id, _ = await new_draft(context.served, context.editor, "Person", template)
    return record_id


async def large_integer_in_the_record(context: Context) -> UUID:
    """A dimension of ``2**64 - 1``: the warning ``LAE-RDF-007`` (issue #293, ADR-0069)."""
    template = {
        **painting("Measured"),
        "dimension": [
            {
                "type": "Dimension",
                "value": 2**64 - 1,
                "unit": {"id": f"{AAT}300379098", "type": "MeasurementUnit", "_label": "cm"},
            }
        ],
    }
    record_id, _ = await new_draft(context.served, context.editor, "HumanMadeObject", template)
    return record_id


SCENARIOS: dict[str, Callable[[Context], Awaitable[UUID]]] = {
    "a clean draft": clean,
    "a warning in the record": warning_in_the_record,
    "a warning in a stub": warning_in_a_stub,
    "a violation in a stub": violation_in_a_stub,
    "a reference through an alias": reference_through_an_alias,
    "a reference to a merged record": reference_to_a_merged_record,
    "an inline metatype in a stub": inline_metatype_in_a_stub,
    "a large integer in the record": large_integer_in_the_record,
}


@pytest.mark.parametrize("scenario", list(SCENARIOS))
async def test_validate_and_publish_report_the_same_diagnostics(
    scenario: str,
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    registry: ImportSummary,  # noqa: F811
) -> None:
    editor = await caller(db_engine)
    context = Context(curated, network, db_engine, editor)
    record_id = await SCENARIOS[scenario](context)

    compared = await validate_and_publish(context.served, editor, record_id)

    own = compared.lists[str(record_id)]
    stubs = compared.validated["stubs"]
    if scenario == "a clean draft":
        assert own == [] and stubs == {}
    elif scenario == "a warning in the record":
        assert [(d["code"], d["severity"]) for d in own] == [("LAE-RDF-006", "warning")]
    elif scenario in ("a warning in a stub", "a violation in a stub"):
        assert len(stubs) == 1
        (found,) = stubs.values()
        wanted = "warning" if scenario == "a warning in a stub" else "violation"
        assert [item["severity"] for item in found["items"]] == [wanted]
    elif scenario == "a reference through an alias":
        assert len(stubs) == 1  # the never-published record behind the alias
        assert [d["path"] for d in severity(own, "violation")] == ["/produced_by/carried_out_by/0"]
    elif scenario == "a large integer in the record":
        assert stubs == {}
        assert [(d["code"], d["path"], d["severity"]) for d in own] == [
            ("LAE-RDF-007", "/dimension/0/value", "warning"),
            (NO_PRIMARY_NAME["code"], NO_PRIMARY_NAME["path"], "warning"),
        ]
        assert own[0]["params"] == {"value": str(2**64 - 1), "indexed": "1.8446744073709552e+19"}
    elif scenario == "a reference to a merged record":
        assert stubs == {}
        assert [d["path"] for d in severity(own, "violation")] == ["/produced_by/carried_out_by/0"]
        assert not any(d["code"] == "LAE-RULE-004" for d in own)  # merged is not deleted
    else:
        assert len(stubs) == 1
        assert (VOCAB_NOT_IN_VALUE_SET, "/classified_as/0", "warning") in [
            (d["code"], d["path"], d["severity"]) for d in own
        ]


# -- 2: aliases ---------------------------------------------------------------------------------


async def test_a_reference_through_an_alias_that_claims_the_wrong_class_is_reported_by_validate(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    place_id, _ = await new_draft(served, editor, "Place", person("Somewhere"))
    states = (await validate(served, editor, place_id)).json()["draft_states"]
    published = await publish(served, editor, place_id, draft_states=states)
    assert published.status_code == 200, published.text
    alias = f"https://old.example.org/place/{place_id}"
    await add_alias(db_engine, alias, place_id)
    record_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", alias))

    validated = await validate(served, editor, record_id)

    assert validated.status_code == 200, validated.text
    body = validated.json()
    assert body["ok"] is False and body["stubs"] == {}
    violations = severity(body["items"], "violation")
    assert [d["path"] for d in violations] == ["/produced_by/carried_out_by/0"]
    refused = await publish(served, editor, record_id, draft_states=body["draft_states"])
    assert (refused.status_code, refused.json()["code"]) == (422, errors.VALIDATION_FAILED)
    assert refused.json()["params"]["records"] == {str(record_id): body["items"]}


# -- 3: a never-published record is checked against its draft -----------------------------------


async def test_a_reference_to_a_never_published_record_is_checked_against_its_draft(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    place_id, place_uri = await new_draft(served, editor, "Place", person("Somewhere"))
    wrong_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("One", place_uri))
    maker_id, maker_uri = await new_draft(served, editor, "Person", person("Ada"))
    right_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Two", maker_uri))

    wrong = (await validate(served, editor, wrong_id)).json()
    right = (await validate(served, editor, right_id)).json()

    assert wrong["ok"] is False
    violations = severity(wrong["items"], "violation")
    assert [d["path"] for d in violations] == ["/produced_by/carried_out_by/0"]
    assert list(wrong["stubs"]) == [str(place_id)]
    assert {s["record_id"] for s in wrong["draft_states"]} == {str(wrong_id), str(place_id)}
    assert right["ok"] is True
    assert severity(right["items"], "violation") == []
    assert list(right["stubs"]) == [str(maker_id)]
    assert {s["record_id"] for s in right["draft_states"]} == {str(right_id), str(maker_id)}


# -- 4: the state of every member ---------------------------------------------------------------


async def draft_rows(engine: AsyncEngine, *record_ids: UUID) -> list[dict[str, Any]]:
    """``(record_id, draft_epoch, last_update_id)`` of the drafts, ascending, as JSON."""
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            select(CrdtDraft.record_id, CrdtDraft.draft_epoch, CrdtDraft.last_update_id)
            .where(CrdtDraft.record_id.in_(record_ids))
            .order_by(CrdtDraft.record_id)
        )
        return [
            {"record_id": str(row[0]), "draft_epoch": row[1], "last_update_id": row[2]}
            for row in rows
        ]


async def test_validate_names_the_state_of_every_bundle_member(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    group_id, group_uri = await new_draft(served, editor, "Group", person("A Society"))
    maker_id, maker_uri = await new_draft(
        served,
        editor,
        "Person",
        {**person("Ada"), "member_of": [{"id": group_uri, "type": "Group", "_label": "x"}]},
    )
    record_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    members = (record_id, maker_id, group_id)

    first = (await validate(served, editor, record_id)).json()
    assert first["draft_states"] == await draft_rows(db_engine, *members)
    assert sorted(first["stubs"]) == sorted([str(maker_id), str(group_id)])

    await edit(
        network,
        group_id,
        editor.id,
        lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": "Another"}),
    )
    second = (await validate(served, editor, record_id)).json()
    assert second["draft_states"] == await draft_rows(db_engine, *members)
    changed = [
        (before["record_id"], before != after)
        for before, after in zip(first["draft_states"], second["draft_states"], strict=True)
    ]
    assert {member for member, moved in changed if moved} == {str(group_id)}


# -- 5: refused like publish --------------------------------------------------------------------


async def test_validate_refuses_a_bundle_like_publish(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    maker_id, maker_uri = await new_draft(served, editor, "Person", person())
    record_id, _ = await new_draft(served, editor, "HumanMadeObject", painting("Engine", maker_uri))
    await network.rooms.close(maker_id, discard=True)

    validated = await validate(served, editor, record_id)
    published = await publish(served, editor, record_id, NO_PRIMARY_NAME, draft_states=[])
    for response in (validated, published):
        assert (response.status_code, response.json()["code"]) == (409, errors.NO_DRAFT)
        assert response.json()["params"] == {"id": str(maker_id)}
    assert (await stored(db_engine, record_id)).counts == UNTOUCHED

    await network.rooms.close(record_id, discard=True)
    no_draft = await validate(served, editor, record_id)
    assert no_draft.status_code == 404
    assert no_draft.json() == {
        "code": "LAE-VALID-002",
        "path": f"/api/records/{record_id}/draft/validate",
        "params": {"id": str(record_id)},
    }

    uri = new_uri()
    await insert_record(
        db_engine,
        titled_record(uri, "A title", "Un titre", f"{AAT}300033618"),
        status=RecordStatus.DELETED,
    )
    deleted = await validate(served, editor, id_of(uri))
    assert deleted.status_code == 409
    assert deleted.json()["code"] == errors.NOT_PUBLISHABLE
    assert deleted.json()["params"] == {"id": str(id_of(uri)), "status": "deleted"}


# -- 6: the corpus ------------------------------------------------------------------------------


async def test_validate_and_publish_agree_on_corpus_records(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """Every sixth corpus record: create, validate, publish with the state (as contract 1.10
    test 4)."""
    editor = await caller(db_engine)
    outcomes: dict[int, int] = {}
    for path in corpus_files()[::6]:
        template = load_record(path)
        created = await served.client.post(
            "/api/records",
            json={"type": template["type"], "template": template},
            headers=editor.headers,
        )
        if created.status_code == 422:  # not a record class, or not hydratable (LAE-REC-005/6)
            continue
        try:
            compared = await validate_and_publish(served, editor, UUID(created.json()["id"]))
        except AssertionError as error:
            raise AssertionError(path.relative_to(CORPUS_DIR).as_posix()) from error
        first = first_status(compared)
        outcomes[first] = outcomes.get(first, 0) + 1
    assert outcomes.get(200, 0) + outcomes.get(409, 0) >= 25, outcomes
    assert outcomes.get(422, 0) >= 1, outcomes


def first_status(compared: Compared) -> int:
    """The status the first publish of ``compared`` answered (422, 409 for warnings, or 200)."""
    if compared.published.status_code == 422:
        return 422
    return 409 if any(severity(items, "warning") for items in compared.lists.values()) else 200


# -- 7: one function ----------------------------------------------------------------------------


async def test_validate_and_publish_share_one_bundle_check(
    served: Served, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(served, editor, "Person", person())
    calls: list[tuple[str, UUID]] = []
    real = service.check_bundle

    async def spy(record: UUID, **kwargs: Any) -> service.CheckedBundle:
        calls.append(("check_bundle", record))
        return await real(record, **kwargs)

    monkeypatch.setattr(service, "check_bundle", spy)
    validated = await validate(served, editor, record_id)
    assert validated.status_code == 200
    assert calls == [("check_bundle", record_id)]
    published = await publish(
        served, editor, record_id, draft_states=validated.json()["draft_states"]
    )
    assert published.status_code == 200, published.text
    assert calls == [("check_bundle", record_id)] * 2
