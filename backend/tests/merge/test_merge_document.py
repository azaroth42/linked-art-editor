"""The merged document and the plan (contract 2.6 §2.1, §2.2; tests 7-9)."""

from __future__ import annotations

import copy
from collections import defaultdict
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.errors import ApiError
from lae.corpus import CORPUS_DIR, corpus_files, load_record
from lae.curation.merge import plan_merge
from lae.curation.merge_document import (
    FieldChoice,
    FieldPlanError,
    default_field_plan,
    merge_documents,
)
from lae.db.models import (
    Enforcement,
    EntityLabel,
    Vocabulary,
    VocabularyMode,
    VocabularyTerm,
)
from lae.ids import is_internal_node_iri, node_iri
from lae.labels.refs import iter_references
from lae.projection import assign_node_iris, hydrate
from lae.validation import validate_document
from lae.vocab.equivalents import NOTHING_KNOWN, Equivalents
from tests.api.conftest import new_uri
from tests.merge.conftest import (
    CONTEXT,
    Curated,
    bulk_loaded,
    current_user,
    fingerprint,
    merge,
    published_person,
    published_referrer,
    services,
)
from tests.publish.conftest import Caller, edit, new_draft, open_draft
from tests.publish.test_publish import set_bootstrap_versions  # noqa: F401

pytestmark_db = pytest.mark.usefixtures("fresh_index")

SOURCE = "https://data.test/id/0190e8a0-0000-7000-8000-00000000000a"
TARGET = "https://data.test/id/0190e8a0-0000-7000-8000-00000000000b"
ALIAS = "https://old.example.org/a"
AAT = "http://vocab.getty.edu/aat/"


def doc(uri: str, **properties: Any) -> dict[str, Any]:
    return assign_node_iris({"@context": CONTEXT, "id": uri, "type": "Person", **properties}, uri)


def merged_of(
    source: dict[str, Any],
    target: dict[str, Any],
    plan: dict[str, Any] | None = None,
    *,
    label: str | None = "Source",
) -> Any:
    return merge_documents(
        source,
        target,
        plan,
        source_uri=SOURCE,
        target_uri=TARGET,
        source_aliases=[ALIAS],
        source_label=label,
        label_language="en",
        mint=lambda: node_iri(TARGET),
        known=NOTHING_KNOWN,
    )


def test_the_merged_label_counts_the_concepts_here() -> None:
    """A type that is a record here is Primary Name for the merged ``_label`` (contract 1.19c)."""
    primary = "https://data.test/id/0190e8a0-0000-7000-8000-0000000000aa"
    names = [
        {"type": "Name", "content": "Plain"},
        {"type": "Name", "content": "Main", "classified_as": [{"id": primary, "type": "Type"}]},
    ]

    def label(known: Equivalents) -> Any:
        merged = merge_documents(
            doc(SOURCE),
            doc(TARGET, identified_by=names),
            None,
            source_uri=SOURCE,
            target_uri=TARGET,
            source_aliases=[],
            source_label=None,
            label_language="en",
            known=known,
            mint=lambda: node_iri(TARGET),
        )
        return merged.data["_label"]

    assert label({primary: frozenset({f"{AAT}300404670"})}) == "Main"
    assert label(NOTHING_KNOWN) == "Plain"


# -- 7: M1-M8 -----------------------------------------------------------------------------------


def test_merged_document_rules() -> None:
    source = doc(
        SOURCE,
        _label="Ada (source)",
        identified_by=[
            {
                "type": "Name",
                "content": "Ada Lovelace",
                "language": [{"id": f"{AAT}300388277", "type": "Language"}],
            },
            {"type": "Name", "content": "Augusta Ada King"},
        ],
        classified_as=[{"id": f"{AAT}1", "type": "Type"}, {"id": f"{AAT}2", "type": "Type"}],
        referred_to_by=[{"type": "LinguisticObject", "content": "A note"}],
        born={
            "type": "Birth",
            "timespan": {
                "type": "TimeSpan",
                "begin_of_the_begin": "1815-12-10T00:00:00Z",
                "end_of_the_end": "1815-12-10T23:59:59Z",
            },
        },
        member_of=[{"id": TARGET, "type": "Group"}],
        equivalent=[{"id": "https://wikidata.example/Q7259", "type": "Person"}],
        residence=[{"id": "https://places.example/london", "type": "Place"}],
    )
    # A node of the source referring to another node of the source.
    first_name = source["identified_by"][0]["id"]
    source["referred_to_by"][0]["about"] = [{"id": first_name, "type": "Name"}]
    target = doc(
        TARGET,
        _label="Ada (target)",
        identified_by=[{"type": "Name", "content": "ada lovelace"}],
        classified_as=[{"id": f"{AAT}2", "type": "Type"}],
        born={
            "type": "Birth",
            "timespan": {
                "type": "TimeSpan",
                "begin_of_the_begin": "1815-01-01T00:00:00Z",
                "end_of_the_end": "1815-12-31T23:59:59Z",
            },
        },
        referred_to_by=[{"type": "LinguisticObject", "content": "A note "}],
        equivalent=[
            {"id": TARGET, "type": "Person"},
            {"id": SOURCE, "type": "Person", "_label": "old"},
        ],
        carried_out=[
            {
                "type": "Activity",
                "_label": "work",
                "influenced_by": [{"id": ALIAS, "type": "Person", "_label": "x"}],
            }
        ],
    )
    before = (copy.deepcopy(source), copy.deepcopy(target))

    # M1 defaults
    plan = default_field_plan(source, target)
    assert plan == {
        "identified_by": FieldChoice.BOTH,
        "classified_as": FieldChoice.BOTH,
        "born": FieldChoice.BOTH,
        "referred_to_by": FieldChoice.BOTH,
        "equivalent": FieldChoice.BOTH,
        "carried_out": FieldChoice.TARGET,
        "member_of": FieldChoice.SOURCE,
        "residence": FieldChoice.SOURCE,
    }

    result = merged_of(source, target)
    data = result.data
    assert (source, target) == before  # inputs untouched
    # M3: root
    assert (data["@context"], data["id"], data["type"]) == (CONTEXT, TARGET, "Person")
    # M2: lists, target first; names by folded content (the source's language joins the target's)
    assert [n["content"] for n in data["identified_by"]] == ["ada lovelace", "Augusta Ada King"]
    assert data["identified_by"][0]["language"] == [{"id": f"{AAT}300388277", "type": "Language"}]
    assert [c["id"] for c in data["classified_as"]] == [f"{AAT}2", f"{AAT}1"]  # by id, target first
    assert [s["content"] for s in data["referred_to_by"]] == ["A note "]  # by stripped content
    # the narrower timespan wins (the source's here)
    assert data["born"]["timespan"]["begin_of_the_begin"] == "1815-12-10T00:00:00Z"
    assert data["born"]["id"] == target["born"]["id"]  # the target's node keeps its id
    # M4: no source node IRI remains; one old IRI, one new IRI
    text = repr(data)
    assert f"{SOURCE}/node/" not in text
    new_name = data["identified_by"][1]["id"]
    assert is_internal_node_iri(new_name, TARGET)
    # M5: references to the source (and its alias) point at the target, without _label
    assert data["member_of"] == [{"id": TARGET, "type": "Group"}]
    assert data["carried_out"][0]["influenced_by"] == [{"id": TARGET, "type": "Person"}]
    # M6: equivalent without the target (the entry that named the source became one, M5),
    # with the source once, with its label
    assert data["equivalent"] == [
        {"id": "https://wikidata.example/Q7259", "type": "Person"},
        {"id": SOURCE, "type": "Person", "_label": "Source"},
    ]
    # M7: self references, in document order
    assert result.self_references == ("/carried_out/0/influenced_by/0", "/member_of/0")
    # M8: the derived label
    assert data["_label"] == "ada lovelace"

    # source / target per property; equivalent always names the source
    only = merged_of(
        source,
        target,
        {
            "identified_by": "source",
            "classified_as": "target",
            "equivalent": "target",
            "residence": "target",
        },
    ).data
    assert [n["content"] for n in only["identified_by"]] == ["Ada Lovelace", "Augusta Ada King"]
    assert [c["id"] for c in only["classified_as"]] == [f"{AAT}2"]
    assert "residence" not in only
    assert [e["id"] for e in only["equivalent"]] == [SOURCE]
    assert only["equivalent"][0] == {"id": SOURCE, "type": "Person", "_label": "Source"}
    # a node of the source still refers to its sibling, under the new IRI
    with_note = merged_of(
        source, target, {"referred_to_by": "source", "identified_by": "source"}
    ).data
    note = with_note["referred_to_by"][0]
    assert note["about"][0]["id"] == with_note["identified_by"][0]["id"]
    assert is_internal_node_iri(note["about"][0]["id"], TARGET)

    # target scalar wins
    scalar = merge_documents(
        {**source, "content": "source"},
        {**target, "content": "target"},
        None,
        source_uri=SOURCE,
        target_uri=TARGET,
        source_aliases=[],
        source_label=None,
        label_language="en",
        mint=lambda: node_iri(TARGET),
        known=NOTHING_KNOWN,
    ).data
    assert scalar["content"] == "target"
    assert {"id": SOURCE, "type": "Person"} in scalar["equivalent"]  # no _label without one

    # unknown property or choice
    for bad in ({"nothing_here": "both"}, {"identified_by": "all"}):
        with pytest.raises(FieldPlanError) as raised:
            merged_of(source, target, bad)
        assert raised.value.property == next(iter(bad))


def test_lists_are_deduplicated_by_id_and_by_content() -> None:
    shared_ref = {"id": f"{AAT}9", "type": "Type"}
    node = {
        "type": "Dimension",
        "value": 3,
        "unit": {"id": f"{AAT}cm", "type": "MeasurementUnit"},
        "classified_as": [{"id": f"{AAT}h", "type": "Type"}],
    }
    source = doc(
        SOURCE,
        dimension=[copy.deepcopy(node)],
        subject_of=[shared_ref, {"type": "LinguisticObject", "content": "x"}],
    )
    target = doc(
        TARGET,
        dimension=[copy.deepcopy(node)],
        subject_of=[shared_ref, {"type": "LinguisticObject", "content": "x"}],
    )
    data = merged_of(source, target).data
    assert len(data["dimension"]) == 1  # same unit, value and classification
    assert (
        len(data["subject_of"]) == 2
    )  # the reference by id, the node by content (node IRIs ignored)


# -- 8: corpus pairs ----------------------------------------------------------------------------


def corpus_pairs(per_class: int = 3) -> list[tuple[str, str]]:
    by_class: dict[str, list[str]] = defaultdict(list)
    for path in corpus_files():
        data = load_record(path)
        if isinstance(data.get("type"), str):
            by_class[data["type"]].append(str(path.relative_to(CORPUS_DIR)))
    pairs: list[tuple[str, str]] = []
    for names in by_class.values():
        pairs += list(zip(names, names[1:], strict=False))[:per_class]
    return pairs


def _violations(data: dict[str, Any], uri: str) -> set[str]:
    found = validate_document(data, uri, None, context_version=1)
    return {item.code for item in found.items if item.severity == "violation"}


@pytest.mark.parametrize(("source_name", "target_name"), corpus_pairs())
def test_merging_corpus_pairs_gives_valid_hydratable_documents(
    source_name: str, target_name: str
) -> None:
    source_uri, target_uri = new_uri(), new_uri()
    source = load_record(CORPUS_DIR / source_name)
    target = load_record(CORPUS_DIR / target_name)
    source["id"], target["id"] = source_uri, target_uri
    source = assign_node_iris(source, source_uri)
    target = assign_node_iris(target, target_uri)
    result = merge_documents(
        source,
        target,
        None,
        source_uri=source_uri,
        target_uri=target_uri,
        source_aliases=[],
        source_label=source.get("_label") if isinstance(source.get("_label"), str) else None,
        label_language="en",
        mint=lambda: node_iri(target_uri),
        known=NOTHING_KNOWN,
    )
    known = _violations(source, source_uri) | _violations(target, target_uri)
    assert _violations(result.data, target_uri) <= known
    hydrate(result.data, target_uri)
    assert f"{source_uri}/node/" not in repr(result.data)
    # The source is named once, by the target's equivalent (M5, M6).
    naming = [ref for ref in iter_references(result.data) if ref["id"] == source_uri]
    assert len(naming) == 1 and any(entry is naming[0] for entry in result.data["equivalent"])


# -- 9: the plan reports instead of raising ----------------------------------------------------


@pytest.mark.usefixtures("fresh_index")
async def test_plan_reports_instead_of_raising(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, db_url: str
) -> None:
    a_uri = new_uri()
    invalid = assign_node_iris(
        {
            "@context": CONTEXT,
            "id": a_uri,
            "type": "Person",
            "_label": "Broken",
            "identified_by": [
                {"type": "Name", "content": "Broken"},
                {"type": "Name", "content": ""},
            ],
        },
        a_uri,
    )
    a_id = await bulk_loaded(db_engine, invalid)
    for title in ("One", "Two"):
        await published_referrer(curated, editor, a_uri, title=title)
    b_id, _ = await new_draft(curated.served, editor, "HumanMadeObject", {"_label": "New"})
    await open_draft(network, b_id)
    from tests.merge.test_merge_transaction import add_name

    await edit(network, b_id, editor.id, add_name("Typed"))
    vocabulary_id = f"test-{uuid7()}"
    other_id = f"test-{uuid7()}"
    async with AsyncSession(db_engine) as session:
        for vid in (vocabulary_id, other_id):
            session.add(
                Vocabulary(
                    id=vid,
                    label={"en": "Test"},
                    mode=VocabularyMode.ENUMERATED,
                    enforcement=Enforcement.ADVISORY,
                )
            )
        await session.flush()
        session.add(VocabularyTerm(vocabulary_id=vocabulary_id, uri=a_uri, position=0))
        session.add(
            EntityLabel(
                uri=a_uri,
                type="Person",
                labels={},
                default_label="Broken",
                vocab_ids=[vocabulary_id, other_id],
            )
        )
        await session.commit()
    svc = services(curated)
    user = current_user(editor)
    ids = (a_id, b_id)
    try:
        before = await fingerprint(db_url, ids)
        low = svc.settings.model_copy(update={"merge_referrer_limit": 1})
        plan = await plan_merge(
            a_id, b_id, None, user, sessions=svc.sessions, qlever=svc.qlever, settings=low
        )
        codes = [problem.code for problem in plan.blocking]
        assert codes == [
            "LAE-MERGE-001",
            "LAE-MERGE-002",
            "LAE-MERGE-003",
            "LAE-MERGE-004",
            "LAE-MERGE-005",
            "LAE-MERGE-008",
        ]
        params = [problem.params for problem in plan.blocking]
        assert params[1] == {"id": str(b_id), "status": "active", "version": 0}
        assert params[2] == {"source_type": "Person", "target_type": "HumanMadeObject"}
        assert params[3] == {"limit": 1}
        assert params[4] == {"vocabularies": [vocabulary_id]}
        assert any(d["code"] == "LAE-RULE-003" for d in params[5]["diagnostics"])
        assert plan.value_set_warnings == sorted([vocabulary_id, other_id])
        assert plan.referrers == 2 and len(plan.referrer_sample) == 2
        unavailable = await plan_merge(
            a_id, b_id, None, user, sessions=svc.sessions, qlever=None, settings=low
        )
        assert [p.code for p in unavailable.blocking] == [
            "LAE-MERGE-001",
            "LAE-MERGE-002",
            "LAE-MERGE-003",
            "LAE-MERGE-008",
            "LAE-REC-008",
        ]
        assert unavailable.blocking[-1].params == {"reason": "qlever_not_configured"}
        assert await fingerprint(db_url, ids) == before
        # Raised, not reported: one record, a bad field plan, an unknown id.
        for call, code in (
            ((a_id, a_id, None), "LAE-MERGE-015"),
            ((a_id, b_id, {"nothing": "both"}), "LAE-MERGE-015"),
            ((a_id, uuid7(), None), "LAE-REC-001"),
        ):
            with pytest.raises(ApiError) as raised:
                await plan_merge(
                    *call, user, sessions=svc.sessions, qlever=svc.qlever, settings=low
                )  # type: ignore[arg-type]
            assert raised.value.code == code
        response = await merge(curated, editor, a_id, b_id)  # execute raises the first problem
        assert (response.status_code, response.json()["code"]) == (409, "LAE-MERGE-001")
        assert await fingerprint(db_url, ids) == before
    finally:
        async with AsyncSession(db_engine) as session:
            await session.execute(
                update(EntityLabel).where(EntityLabel.uri == a_uri).values(vocab_ids=[])
            )
            for vid in (vocabulary_id, other_id):
                vocabulary = await session.get(Vocabulary, vid)
                if vocabulary is not None:
                    await session.delete(vocabulary)
            await session.commit()


async def test_a_plan_for_mergeable_records_has_no_problem(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    response = await merge(curated, editor, a_id, b_id, plan=True)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["blocking"], body["source_version"], body["target_version"]) == ([], 1, 1)
    assert body["merged"]["id"] == b_uri
