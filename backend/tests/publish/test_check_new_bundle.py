"""``check_new_bundle``: new documents are checked as publish checks drafts (Step 2.15).

Contract 2.15 §2.4 and §5 tests 1-4. A batch import checks the records it creates with
``lae.publish.service.check_new_bundle``; for the documents that ``_collect`` would collect from
one root it must give, member by member, what ``check_bundle`` gives for the same documents held
as drafts of ``version = 0`` records (ADR-0046: one check).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.errors import ApiError
from lae.batch.service import _OneDraft
from lae.corpus import corpus_files, load_record
from lae.crdt.rooms import Snapshot
from lae.publish import errors, service
from lae.publish.service import NewDocument, check_new_bundle
from lae.vocab.loader import ImportSummary
from tests.api.conftest import insert_record
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    curated_fixture,
    fresh_index_fixture,
    index_fixture,
    services,
)
from tests.publish.conftest import Network, caller, new_draft, new_uri, painting, person
from tests.publish.test_validate_parity import SCENARIOS, Context
from tests.vocab.conftest import registry  # noqa: F401  (fixture)

CONTEXT_VERSION = 1


def _items(found: Any) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in found.items]


async def _both(
    curated: Curated, engine: AsyncEngine, root: UUID
) -> tuple[service.CheckedBundle, service.CheckedBundle]:
    """``check_bundle(root)`` over the live drafts, and ``check_new_bundle`` of its members'
    draft documents."""
    context_version = services(curated).settings.context_version
    async with AsyncSession(engine) as session:
        checked = await service.check_bundle(
            root,
            session=session,
            snapshots=services(curated).crdt,
            context_version=context_version,
        )
        documents = [
            NewDocument(member, checked.documents[member].uri, document.snapshot.jsonld)
            for member, document in sorted(checked.documents.items())
        ]
        fresh = await check_new_bundle(documents, session=session, context_version=context_version)
    return checked, fresh


@pytest.mark.parametrize("scenario", list(SCENARIOS))
async def test_new_documents_are_resolved_and_validated_as_publish_does(
    scenario: str,
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    registry: ImportSummary,  # noqa: F811
) -> None:
    editor = await caller(db_engine)
    root = await SCENARIOS[scenario](Context(curated, network, db_engine, editor))

    checked, fresh = await _both(curated, db_engine, root)

    assert sorted(fresh.documents) == sorted(checked.documents)
    assert fresh.record_id == min(checked.documents)
    for member in checked.documents:
        assert _items(fresh.diagnostics(member)) == _items(checked.diagnostics(member)), member
        assert fresh.documents[member].jsonld == checked.documents[member].jsonld
        assert fresh.documents[member].kept == checked.documents[member].kept
    # The scenarios differ: at least one finds something, so equality is not vacuous.
    if scenario != "a clean draft":
        assert any(checked.diagnostics(member).items for member in checked.documents)


EVERY_SIXTH = corpus_files()[::6]


async def test_check_new_bundle_and_check_bundle_agree_on_corpus_records(
    db_engine: AsyncEngine,
) -> None:
    assert EVERY_SIXTH
    found_any = False
    for path in EVERY_SIXTH:
        data = load_record(path)
        uri = new_uri()
        data["id"] = uri
        row = await insert_record(db_engine, data, version=0)
        snapshot = Snapshot(
            record_id=row.id,
            jsonld=data,
            contributors=[],
            draft_epoch=0,
            base_version=0,
            last_update_id=0,
        )
        async with AsyncSession(db_engine) as session:
            try:
                checked = await service.check_bundle(
                    row.id,
                    session=session,
                    snapshots=_OneDraft(snapshot),
                    context_version=CONTEXT_VERSION,
                )
            except ApiError as error:  # the same refusal must come from both
                with pytest.raises(ApiError) as raised:
                    await check_new_bundle(
                        [NewDocument(row.id, uri, data)],
                        session=session,
                        context_version=CONTEXT_VERSION,
                    )
                assert (raised.value.code, raised.value.params) == (error.code, error.params)
                continue
            fresh = await check_new_bundle(
                [NewDocument(row.id, uri, data)], session=session, context_version=CONTEXT_VERSION
            )
        assert list(fresh.documents) == [row.id] == list(checked.documents), path.name
        assert _items(fresh.diagnostics(row.id)) == _items(checked.diagnostics(row.id)), path.name
        found_any = found_any or bool(checked.diagnostics(row.id).items)
    assert found_any  # some corpus record has diagnostics: the comparison saw real lists


async def test_a_reference_to_somebody_elses_unpublished_record_is_refused(
    served: Any, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    stranger_id, stranger_uri = await new_draft(served, editor, "Person", person("Draft Only"))
    member_id, member_uri = UUID(str(uuid7())), new_uri()
    other_id, other_uri = UUID(str(uuid7())), new_uri()
    # A member's own row may exist at version 0: members are the bundle by definition.
    await insert_record(
        db_engine,
        {"id": other_uri, "type": "Person", "_label": "Other"},
        version=0,
    )
    member = NewDocument(
        member_id, member_uri, {"id": member_uri, "type": "HumanMadeObject", **painting("A")}
    )

    async with AsyncSession(db_engine) as session:
        with pytest.raises(ApiError) as raised:
            await check_new_bundle(
                [
                    NewDocument(
                        member_id,
                        member_uri,
                        {
                            "id": member_uri,
                            "type": "HumanMadeObject",
                            **painting("Engine", stranger_uri, other_uri),
                        },
                    ),
                    NewDocument(other_id, other_uri, {"id": other_uri, "type": "Person"}),
                ],
                session=session,
                context_version=CONTEXT_VERSION,
            )
        assert (raised.value.status_code, raised.value.code) == (409, errors.NO_DRAFT)
        assert raised.value.params == {"id": str(stranger_id)}

        unit = await check_new_bundle(
            [
                NewDocument(
                    member_id,
                    member_uri,
                    {
                        "id": member_uri,
                        "type": "HumanMadeObject",
                        **painting("Engine", other_uri),
                    },
                ),
                NewDocument(
                    other_id,
                    other_uri,
                    {"id": other_uri, "type": "Person", **person("Other")},
                ),
            ],
            session=session,
            context_version=CONTEXT_VERSION,
        )
        assert sorted(unit.documents) == sorted([member_id, other_id])
        alone = await check_new_bundle([member], session=session, context_version=1)
        assert list(alone.documents) == [member_id]


async def test_collect_still_resolves_through_the_shared_helper(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = await caller(db_engine)
    stub_id, stub_uri = await new_draft(curated.served, editor, "Person", person("A Maker"))
    root_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", painting("Engine", stub_uri)
    )
    calls: list[UUID] = []
    real = service._resolve

    async def spy(session: AsyncSession, jsonld: dict[str, Any], record_id: UUID) -> Any:
        calls.append(record_id)
        return await real(session, jsonld, record_id)

    monkeypatch.setattr(service, "_resolve", spy)

    checked, fresh = await _both(curated, db_engine, root_id)

    assert sorted(checked.documents) == sorted([root_id, stub_id])
    # check_bundle resolved the record and its stub once each, then check_new_bundle did.
    assert sorted(calls[:2]) == sorted([root_id, stub_id])
    assert sorted(calls[2:]) == sorted([root_id, stub_id])
    assert len(calls) == 4
    assert sorted(fresh.documents) == sorted(checked.documents)
