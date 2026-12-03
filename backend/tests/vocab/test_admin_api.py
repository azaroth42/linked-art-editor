"""The Vocabulary Manager's endpoints (Phase 2 Step 2.4, ``lae.api.vocab_admin``)."""

from __future__ import annotations

import io
import zipfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.vocab_admin import VOCAB_ADMIN_CODES
from lae.db.models import EntityLabel, VocabularyMembership
from lae.validation.vocab_rules import current_rules
from lae.vocab import admin
from lae.vocab.admin import build_usage_query
from lae.vocab.loader import VOCAB_DIR, ImportSummary
from lae.vocab.service import clear_bundle_cache
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served, serve_app
from tests.vocab.conftest import (
    AAT,
    QLEVER_URL,
    FakeQLever,
    Labels,
    fresh_uri,
    int_cell,
    iri_cell,
)

BUNDLE = "/api/vocab/bundle"
BINDINGS = "/api/vocab/bindings"
GENDER = "vocab:gender"
PARTS = "vocab:person_name_parts"
GIVEN, MIDDLE, FAMILY = (f"{AAT}{n}" for n in ("300404651", "300404654", "300404652"))
FEMALE, MALE = f"{AAT}300189557", f"{AAT}300189559"


def read_text(file: Path) -> str:
    """The file's text, or ``""`` when it does not exist."""
    return file.read_text() if file.exists() else ""


def path(vocabulary_id: str, sub: str = "") -> str:
    return f"/api/vocab/{vocabulary_id}{sub}"


@pytest.fixture
def shapes_file(tmp_path: Path) -> Path:
    return tmp_path / "shapes" / "_generated_vocab.ttl"


@pytest.fixture
def qlever() -> FakeQLever:
    return FakeQLever(lambda query: (["?x"], []))


@pytest.fixture
async def served(db_url: str, shapes_file: Path, qlever: FakeQLever) -> AsyncIterator[Served]:
    # Every write regenerates the shapes: never into the repository's profiles/shapes/.
    async with serve_app(
        db_url,
        vocab_shapes_file=shapes_file,
        qlever_url=QLEVER_URL,
        http_transport=httpx.MockTransport(qlever.handle),
    ) as running:
        yield running


@pytest.fixture
async def offline(db_url: str, shapes_file: Path) -> AsyncIterator[Served]:
    """The application without QLever."""
    async with serve_app(db_url, vocab_shapes_file=shapes_file) as running:
        yield running


@pytest.fixture
async def vocab_admin(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Vocabulary Admin", "manage_vocabularies")


@pytest.fixture
async def editor(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Editor", "edit_draft", "publish")


@pytest.fixture
def audits(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every ``write_admin_audit`` call, in order."""
    calls: list[dict[str, Any]] = []
    original = admin.write_admin_audit

    async def record(session: AsyncSession, **entry: Any) -> None:
        calls.append(entry)
        await original(session, **entry)

    monkeypatch.setattr(admin, "write_admin_audit", record)
    return calls


async def etag(served: Served, headers: dict[str, str]) -> str:
    response = await served.client.get(BUNDLE, headers=headers)
    assert response.status_code == 200
    return response.headers["etag"]


async def bundle_set(served: Served, headers: dict[str, str], vocabulary_id: str) -> Any:
    body = (await served.client.get(BUNDLE, headers=headers)).json()
    return next(v for v in body["vocabularies"] if v["id"] == vocabulary_id)


async def members(engine: AsyncEngine, vocabulary_id: str) -> set[str]:
    async with AsyncSession(engine) as session:
        return set(
            await session.scalars(
                select(VocabularyMembership.uri).where(
                    VocabularyMembership.vocabulary_id == vocabulary_id
                )
            )
        )


def definition(value_set: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """A ``PUT /api/vocab/{id}`` body from a ``GET`` answer."""
    body = {key: value_set[key] for key in ("label", "scope_note", "mode", "enforcement", "rule")}
    return {**body, **changes}


def terms_body(value_set: dict[str, Any]) -> list[dict[str, Any]]:
    keys = ("uri", "label", "scope_note", "is_default", "deprecated", "flags")
    return [{key: term[key] for key in keys} for term in value_set["terms"]]


# --- permissions --------------------------------------------------------------------------------

WRITES: list[tuple[str, str, Callable[[], Any]]] = [
    ("GET", path(GENDER), lambda: None),
    ("PUT", path(GENDER), lambda: {"label": {"en": "x"}, "mode": "rule", "enforcement": "strict"}),
    ("DELETE", path(GENDER), lambda: None),
    ("PUT", path(GENDER, "/terms"), lambda: []),
    ("POST", path(GENDER, "/refresh"), lambda: None),
    ("GET", path(GENDER, "/usage"), lambda: None),
    ("PUT", BINDINGS, lambda: []),
    ("GET", "/api/vocab/export", lambda: None),
]


@pytest.mark.parametrize(("method", "url", "body"), WRITES)
async def test_every_endpoint_needs_manage_vocabularies(
    served: Served,
    registry: ImportSummary,
    editor: dict[str, str],
    method: str,
    url: str,
    body: Callable[[], Any],
) -> None:
    anonymous = await served.client.request(method, url, json=body())
    assert anonymous.status_code == 401
    denied = await served.client.request(method, url, json=body(), headers=editor)
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "LAE-AUTH-001"
    assert denied.json()["params"]["missing"] == ["manage_vocabularies"]


async def test_import_needs_manage_vocabularies(
    served: Served, registry: ImportSummary, editor: dict[str, str]
) -> None:
    files = {"files": ("gender.yaml", (VOCAB_DIR / "gender.yaml").read_bytes())}
    denied = await served.client.post("/api/vocab/import", files=files, headers=editor)
    assert denied.status_code == 403


# --- reading ------------------------------------------------------------------------------------


async def test_a_value_set_is_read_with_its_curated_fields_and_bindings(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    response = await served.client.get(path("vocab:identifier_types"), headers=vocab_admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "enumerated" and body["version"] == 2 and body["rule"] is None
    accession = body["terms"][0]
    assert accession["is_default"] and accession["flags"] == {"unique": True}
    assert body["terms"][2]["flags"] == {"unique": True}  # System Number (Step 2.10)
    assert accession["label"]["en"] == accession["default_label"]
    assert body["members"] == len(body["terms"])
    assert {(b["entity_class"], b["property_path"]) for b in body["bindings"]} >= {
        ("HumanMadeObject", "identified_by[Identifier].classified_as")
    }
    gender = (await served.client.get(path(GENDER), headers=vocab_admin)).json()
    assert gender["rule"]["metatype_uris"] == [f"{AAT}300055147"]
    missing = await served.client.get(path("vocab:nope"), headers=vocab_admin)
    assert missing.status_code == 404 and missing.json()["code"] == "LAE-VOCAB-001"


# --- terms --------------------------------------------------------------------------------------


async def test_reordering_terms_moves_the_registry_version(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    shapes_file: Path,
    audits: list[dict[str, Any]],
    db_engine: AsyncEngine,
) -> None:
    before_etag = await etag(served, vocab_admin)
    parts = (await served.client.get(path(PARTS), headers=vocab_admin)).json()
    terms = terms_body(parts)
    terms[0], terms[1] = terms[1], terms[0]
    response = await served.client.put(path(PARTS, "/terms"), json=terms, headers=vocab_admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [t["uri"] for t in body["terms"]][:3] == [MIDDLE, GIVEN, FAMILY]
    assert body["version"] == parts["version"] + 1
    after_etag = await etag(served, vocab_admin)
    assert after_etag != before_etag
    listed = await bundle_set(served, vocab_admin, PARTS)
    assert [t["uri"] for t in listed["terms"]][:2] == [MIDDLE, GIVEN]
    assert read_text(shapes_file).startswith("# Generated by `lae vocab import`")
    assert audits[-1]["action"] == "vocab.terms" and audits[-1]["target"] == PARTS
    assert audits[-1]["after"][0]["uri"] == MIDDLE

    # The same list again changes nothing.
    again = await served.client.put(path(PARTS, "/terms"), json=terms, headers=vocab_admin)
    assert again.json()["version"] == body["version"]
    assert await etag(served, vocab_admin) == after_etag

    # Dropping a term of an enumerated set drops it from the membership at once.
    dropped = await served.client.put(path(PARTS, "/terms"), json=terms[:-1], headers=vocab_admin)
    assert dropped.status_code == 200
    assert await members(db_engine, PARTS) == {t["uri"] for t in terms[:-1]}


async def test_deprecating_a_term_is_a_term_list_write(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    parts = (await served.client.get(path(PARTS), headers=vocab_admin)).json()
    terms = terms_body(parts)
    terms[1]["deprecated"] = True
    terms[1]["label"] = {"en": "Middle", "fr": "Deuxième prénom"}
    terms[1]["scope_note"] = {"en": "Use for any name between the given and family names."}
    response = await served.client.put(path(PARTS, "/terms"), json=terms, headers=vocab_admin)
    assert response.status_code == 200, response.text
    middle = await bundle_set(served, vocab_admin, PARTS)
    term = next(t for t in middle["terms"] if t["uri"] == MIDDLE)
    assert term["deprecated"] and term["default_label"] == "Middle"
    assert term["label"]["fr"] == "Deuxième prénom"


async def test_invalid_term_lists_are_refused(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    parts = (await served.client.get(path(PARTS), headers=vocab_admin)).json()
    terms = terms_body(parts)
    duplicate = [*terms, terms[0]]
    response = await served.client.put(path(PARTS, "/terms"), json=duplicate, headers=vocab_admin)
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "LAE-VOCAB-003"
    assert body["params"]["problems"] == [
        {"path": f"$.terms[{len(terms)}].uri", "keyword": "unique"}
    ]
    bad = [{**terms[0], "uri": "aat:300404651", "label": {"fr": "prénom"}}]
    response = await served.client.put(path(PARTS, "/terms"), json=bad, headers=vocab_admin)
    problems = response.json()["params"]["problems"]
    assert {"path": "$.terms[0].uri", "keyword": "pattern"} in problems
    assert {"path": "$.terms[0].label", "keyword": "required"} in problems
    # An enumerated set needs a term.
    empty = await served.client.put(path(PARTS, "/terms"), json=[], headers=vocab_admin)
    assert empty.status_code == 422
    # A rule set may have no pinned terms.
    unpinned = await served.client.put(path(GENDER, "/terms"), json=[], headers=vocab_admin)
    assert unpinned.status_code == 200 and unpinned.json()["terms"] == []
    unknown = await served.client.put(path("vocab:nope", "/terms"), json=[], headers=vocab_admin)
    assert unknown.status_code == 404


# --- definitions --------------------------------------------------------------------------------


async def test_changing_the_enforcement_recompiles_validation(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    db_engine: AsyncEngine,
    audits: list[dict[str, Any]],
) -> None:
    before_etag = await etag(served, vocab_admin)
    gender = (await served.client.get(path(GENDER), headers=vocab_admin)).json()
    response = await served.client.put(
        path(GENDER), json=definition(gender, enforcement="strict"), headers=vocab_admin
    )
    assert response.status_code == 200, response.text
    assert response.json()["enforcement"] == "strict"
    assert response.json()["version"] == gender["version"] + 1
    assert response.json()["terms"] == gender["terms"]
    assert await etag(served, vocab_admin) != before_etag
    binding = next(
        b
        for b in (await served.client.get(BUNDLE, headers=vocab_admin)).json()["bindings"]
        if b["vocabulary_id"] == GENDER
    )
    assert binding["effective_enforcement"] == "strict"
    async with AsyncSession(db_engine) as session:
        rules = await current_rules(session)
    person = next(
        r for r in rules if r.entity_class == "Person" and r.property_path == "classified_as"
    )
    strict = next(v for v in person.value_sets if v.vocabulary_id == GENDER)
    assert strict.enforcement == "strict"
    assert audits[-1]["action"] == "vocab.update"
    assert audits[-1]["before"]["enforcement"] == "extensible"
    assert audits[-1]["after"]["enforcement"] == "strict"

    # Unchanged: no write, the ETag stays.
    unchanged_etag = await etag(served, vocab_admin)
    again = await served.client.put(
        path(GENDER), json=definition(gender, enforcement="strict"), headers=vocab_admin
    )
    assert again.json()["version"] == gender["version"] + 1
    assert await etag(served, vocab_admin) == unchanged_etag


async def test_the_mode_can_be_switched(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str], db_engine: AsyncEngine
) -> None:
    gender = (await served.client.get(path(GENDER), headers=vocab_admin)).json()
    # An enumerated set has no rule.
    refused = await served.client.put(
        path(GENDER), json=definition(gender, mode="enumerated"), headers=vocab_admin
    )
    assert refused.status_code == 422
    assert {"path": "$", "keyword": "not"} in refused.json()["params"]["problems"]
    enumerated = await served.client.put(
        path(GENDER), json=definition(gender, mode="enumerated", rule=None), headers=vocab_admin
    )
    assert enumerated.status_code == 200, enumerated.text
    assert await members(db_engine, GENDER) == {FEMALE, MALE}
    # A rule set needs its rule back.
    refused = await served.client.put(
        path(GENDER), json=definition(gender, rule=None), headers=vocab_admin
    )
    assert refused.status_code == 422
    assert {"path": "$", "keyword": "required"} in refused.json()["params"]["problems"]
    back = await served.client.put(path(GENDER), json=definition(gender), headers=vocab_admin)
    assert back.status_code == 200 and back.json()["mode"] == "rule"


async def test_a_value_set_is_created_and_deleted(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    db_engine: AsyncEngine,
    labels: Labels,
    shapes_file: Path,
) -> None:
    concept = await labels.put(fresh_uri(), "Recto")
    new_id = "vocab:sides"
    body = {
        "label": {"en": "Sides", "fr": "Faces"},
        "scope_note": None,
        "mode": "enumerated",
        "enforcement": "advisory",
        "rule": None,
        "terms": [{"uri": concept}],
    }
    count_before = len(
        (await served.client.get(BUNDLE, headers=vocab_admin)).json()["vocabularies"]
    )
    created = await served.client.put(path(new_id), json=body, headers=vocab_admin)
    assert created.status_code == 201, created.text
    assert created.json()["version"] == 1
    assert created.json()["terms"][0]["default_label"] == "Recto"
    assert await members(db_engine, new_id) == {concept}
    async with AsyncSession(db_engine) as session:
        row = await session.get(EntityLabel, concept)
        assert row is not None and row.vocab_ids == [new_id]
    # Bind it, so it cannot be deleted; unbind it, and it can.
    all_bindings = (await served.client.get(BUNDLE, headers=vocab_admin)).json()["bindings"]
    bound = [
        {k: b[k] for k in ("entity_class", "property_path", "vocabulary_id", "enforcement")}
        for b in all_bindings
    ]
    extra = {
        "entity_class": "HumanMadeObject",
        "property_path": "classified_as",
        "vocabulary_id": new_id,
        "enforcement": "strict",
    }
    response = await served.client.put(BINDINGS, json=[*bound, extra], headers=vocab_admin)
    assert response.status_code == 200, response.text
    assert "vocab-HumanMadeObject-classified_as-vocab:sides" not in read_text(shapes_file)
    refused = await served.client.delete(path(new_id), headers=vocab_admin)
    assert refused.status_code == 409
    assert refused.json()["code"] == "LAE-VOCAB-004"
    assert refused.json()["params"] == {"vocabulary_id": new_id, "bindings": 1}
    assert (await served.client.put(BINDINGS, json=bound, headers=vocab_admin)).status_code == 200
    deleted = await served.client.delete(path(new_id), headers=vocab_admin)
    assert deleted.status_code == 204
    vocabularies = (await served.client.get(BUNDLE, headers=vocab_admin)).json()["vocabularies"]
    assert len(vocabularies) == count_before
    async with AsyncSession(db_engine) as session:
        row = await session.get(EntityLabel, concept)
        assert row is not None and row.vocab_ids == []
    missing = await served.client.delete(path(new_id), headers=vocab_admin)
    assert missing.status_code == 404


async def test_invalid_definitions_are_refused(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    body = {"label": {"fr": "x"}, "mode": "enumerated", "enforcement": "strict"}
    response = await served.client.put(path("Not An Id"), json=body, headers=vocab_admin)
    assert response.status_code == 422
    problems = response.json()["params"]["problems"]
    assert {"path": "$.id", "keyword": "pattern"} in problems
    assert {"path": "$.label", "keyword": "required"} in problems
    assert {"path": "$", "keyword": "required"} in problems  # an enumerated set needs terms
    unknown_level = await served.client.put(
        path("vocab:x"), json={**body, "enforcement": "loud"}, headers=vocab_admin
    )
    assert unknown_level.status_code == 422  # FastAPI's own body validation


# --- bindings -----------------------------------------------------------------------------------


async def test_bindings_are_replaced_as_a_list(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    audits: list[dict[str, Any]],
) -> None:
    before_etag = await etag(served, vocab_admin)
    stored = (await served.client.get(BUNDLE, headers=vocab_admin)).json()["bindings"]
    keys = ("entity_class", "property_path", "vocabulary_id", "enforcement")
    bindings = [{k: b[k] for k in keys} for b in stored]
    gender = next(b for b in bindings if b["vocabulary_id"] == GENDER)
    gender["enforcement"] = "strict"
    bindings = [b for b in bindings if b["vocabulary_id"] != "vocab:style"]
    assert len(bindings) < len(stored)
    response = await served.client.put(BINDINGS, json=bindings, headers=vocab_admin)
    assert response.status_code == 200, response.text
    assert len(response.json()) == len(bindings)
    assert await etag(served, vocab_admin) != before_etag
    after = (await served.client.get(BUNDLE, headers=vocab_admin)).json()["bindings"]
    assert not any(b["vocabulary_id"] == "vocab:style" for b in after)
    gender_after = next(b for b in after if b["vocabulary_id"] == GENDER)
    assert gender_after["enforcement"] == gender_after["effective_enforcement"] == "strict"
    assert audits[-1]["action"] == "vocab.bindings"
    assert len(audits[-1]["before"]) == len(stored)

    # The same list again: no write, no audit entry.
    count = len(audits)
    same_etag = await etag(served, vocab_admin)
    assert (
        await served.client.put(BINDINGS, json=bindings, headers=vocab_admin)
    ).status_code == 200
    assert len(audits) == count and await etag(served, vocab_admin) == same_etag


async def test_invalid_bindings_are_refused(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    good = {
        "entity_class": "Person",
        "property_path": "classified_as",
        "vocabulary_id": GENDER,
        "enforcement": None,
    }
    bindings = [
        good,
        good,
        {**good, "vocabulary_id": "vocab:nope"},
        {**good, "property_path": "no_such_key.classified_as"},
        {**good, "entity_class": "Painting"},
    ]
    response = await served.client.put(BINDINGS, json=bindings, headers=vocab_admin)
    assert response.status_code == 422
    assert response.json()["params"]["problems"] == [
        {"path": "$[1]", "keyword": "unique"},
        {"path": "$[2].vocabulary_id", "keyword": "unknown_value_set"},
        {"path": "$[3].property_path", "keyword": "context"},
        {"path": "$[4].entity_class", "keyword": "enum"},
    ]


# --- refresh and usage --------------------------------------------------------------------------


async def test_refresh_runs_the_membership_query(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    qlever: FakeQLever,
    db_engine: AsyncEngine,
    audits: list[dict[str, Any]],
) -> None:
    found = fresh_uri()
    qlever.answer = lambda query: (["?concept"], [[iri_cell(found)]])
    response = await served.client.post(path(GENDER, "/refresh"), headers=vocab_admin)
    assert response.status_code == 200, response.text
    assert response.json() == {"vocabulary_id": GENDER, "count": 3}
    assert "P2_has_type" in qlever.queries[-1]
    assert await members(db_engine, GENDER) == {FEMALE, MALE, found}
    assert audits[-1]["action"] == "vocab.refresh"
    assert audits[-1]["after"] == {"members": 3, "qlever": True}

    qlever.fail = True
    failed = await served.client.post(path(GENDER, "/refresh"), headers=vocab_admin)
    assert failed.status_code == 503 and failed.json()["code"] == "LAE-VOCAB-005"
    assert await members(db_engine, GENDER) == {FEMALE, MALE, found}
    unknown = await served.client.post(path("vocab:nope", "/refresh"), headers=vocab_admin)
    assert unknown.status_code == 404


async def test_usage_counts_each_term_in_qlever(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str], qlever: FakeQLever
) -> None:
    qlever.answer = lambda query: (["?uri", "?n"], [[iri_cell(MALE), int_cell(7)]])
    response = await served.client.get(path(GENDER, "/usage"), headers=vocab_admin)
    assert response.status_code == 200, response.text
    assert response.json() == [{"uri": FEMALE, "count": 0}, {"uri": MALE, "count": 7}]
    query = qlever.queries[-1]
    assert f"<{FEMALE}>" in query and "GROUP BY ?uri" in query and "COUNT(?s)" in query
    qlever.fail = True
    failed = await served.client.get(path(GENDER, "/usage"), headers=vocab_admin)
    assert failed.status_code == 503


async def test_usage_without_qlever_is_the_nightly_count(
    offline: Served, registry: ImportSummary, vocab_admin: dict[str, str], labels: Labels
) -> None:
    await labels.put(FEMALE, "female", usage_count=12)
    response = await offline.client.get(path(GENDER, "/usage"), headers=vocab_admin)
    assert response.json() == [{"uri": FEMALE, "count": 12}, {"uri": MALE, "count": 0}]


def test_the_usage_query_counts_default_graph_triples() -> None:
    query = build_usage_query([FEMALE, MALE])
    assert "VALUES ?uri" in query
    assert "GRAPH <http://qlever.cs.uni-freiburg.de/builtin-functions/default-graph>" in query
    assert "?s ?p ?uri" in query
    with pytest.raises(ValueError):
        build_usage_query(["http://example.org/a b"])


# --- import and export --------------------------------------------------------------------------


async def test_export_is_the_registry_as_files(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    response = await served.client.get("/api/vocab/export", headers=vocab_admin)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "vocab-export.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = sorted(archive.namelist())
        expected = sorted(p.name for p in VOCAB_DIR.iterdir() if not p.name.startswith("."))
        assert names == expected
        for name in names:
            assert archive.read(name) == (VOCAB_DIR / name).read_bytes(), name


async def test_import_upserts_uploaded_files(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    shapes_file: Path,
    audits: list[dict[str, Any]],
) -> None:
    before_etag = await etag(served, vocab_admin)
    text = (VOCAB_DIR / "gender.yaml").read_text()
    strict = text.replace("enforcement: extensible", "enforcement: strict")
    response = await served.client.post(
        "/api/vocab/import",
        files=[("files", ("gender.yaml", strict.encode()))],
        headers=vocab_admin,
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == [GENDER]
    assert response.json()["files"] == 1
    assert await etag(served, vocab_admin) != before_etag
    assert read_text(shapes_file)
    assert audits[-1]["action"] == "vocab.import"

    # A zip of files, as the export writes them.
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("vocab/gender.yaml", text)
        archive.writestr("vocab/_schema.json", "{}")
    response = await served.client.post(
        "/api/vocab/import",
        files=[("files", ("vocab.zip", packed.getvalue()))],
        headers=vocab_admin,
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == [GENDER]
    assert (await bundle_set(served, vocab_admin, GENDER))["enforcement"] == "extensible"


async def test_invalid_imports_change_nothing(
    served: Served, registry: ImportSummary, vocab_admin: dict[str, str]
) -> None:
    before_etag = await etag(served, vocab_admin)
    text = (VOCAB_DIR / "gender.yaml").read_text().replace("mode: rule", "mode: sometimes")
    response = await served.client.post(
        "/api/vocab/import",
        files=[
            ("files", ("gender.yaml", text.encode())),
            ("files", ("notes.txt", b"hello")),
        ],
        headers=vocab_admin,
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "LAE-VOCAB-006"
    assert body["params"]["problems"] == ["notes.txt: unexpected file; Value Set files are *.yaml"]
    schema_error = await served.client.post(
        "/api/vocab/import",
        files=[("files", ("gender.yaml", text.encode()))],
        headers=vocab_admin,
    )
    assert schema_error.status_code == 422
    assert schema_error.json()["params"]["problems"][0].startswith("gender.yaml: $.value_sets[0]")
    assert await etag(served, vocab_admin) == before_etag


def test_every_admin_code_is_distinct() -> None:
    assert len(set(VOCAB_ADMIN_CODES)) == len(VOCAB_ADMIN_CODES)


@pytest.fixture(autouse=True)
def _fresh_bundle() -> None:
    clear_bundle_cache()


async def test_oversized_zips_are_refused_before_unpacking(
    served: Served,
    registry: ImportSummary,
    vocab_admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin, "MAX_IMPORT_BYTES", 100)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.yaml", "x" * 80)
        archive.writestr("b.yaml", "y" * 80)
    response = await served.client.post(
        "/api/vocab/import",
        files=[("files", ("big.zip", packed.getvalue()))],
        headers=vocab_admin,
    )
    assert response.status_code == 422
    assert response.json()["params"]["problems"] == ["the files hold more than 100 bytes"]
