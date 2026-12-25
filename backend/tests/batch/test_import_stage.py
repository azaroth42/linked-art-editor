"""Batch import: staging, ids, kinds, bad items, limits, duplicates, units, the one check,
decisions (Step 2.15; contract 2.15 §3.1-§3.4, §5 tests 5-13).

Items are staged through ``POST /api/batches/import`` or ``stage_import``; the stack is the batch
tests' (``tests.batch.conftest``).
"""

from __future__ import annotations

import gzip
import io
import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.errors import ApiError
from lae.batch import errors, import_commit, importing
from lae.batch.importing import CheckedItem, stage_import
from lae.batch.sources import ImportSource
from lae.db.models import (
    EditBatch,
    EditBatchItem,
    EntityLabel,
    EntityLabelStatus,
    OutboxEvent,
    Record,
    RecordAlias,
    RecordRevision,
)
from lae.ids import NODE_PATH, record_uri
from lae.publish.service import NewDocument
from tests.batch.conftest import (
    Curated,
    IndexClient,
    batch_view,
    codes,
    commit_reviewed,
    decide,
    import_items,
    jsonl,
    new_uri,
    person_doc,
    staged_import,
)
from tests.merge.conftest import current_user, published_person, services
from tests.publish.conftest import Caller, add_alias

pytestmark = pytest.mark.usefixtures("fresh_index")

NODE = "01a2434e-e8bb-7375-a9a1-2b6629a45a3a"
COUNTED = (Record, RecordAlias, EntityLabel, RecordRevision, OutboxEvent)


async def counts(engine: AsyncEngine) -> dict[str, int]:
    async with AsyncSession(engine) as session:
        found = {
            model.__tablename__: int(
                await session.scalar(select(func.count()).select_from(model)) or 0
            )
            for model in (*COUNTED, EditBatch, EditBatchItem)
        }
    return found


def group_doc(name: str, uri: str | None = None, **more: Any) -> dict[str, Any]:
    document = person_doc(name, uri, **more)
    document["type"] = "Group"
    return document


def source(content: bytes, name: str = "items.jsonl") -> ImportSource:
    return ImportSource.from_stream(name, io.BytesIO(content))


# -- 5 ------------------------------------------------------------------------------------------


async def test_staging_writes_one_batch_and_its_items_and_nothing_else(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, known = await published_person(curated, editor, "Someone Known")
    alias = f"https://old.example.org/people/{UUID(int=5)}"
    async with AsyncSession(db_engine) as session:
        known_id = await session.scalar(select(Record.id).where(Record.uri == known))
    assert known_id is not None
    await add_alias(db_engine, alias, known_id)
    content = jsonl(
        person_doc("Anna Stage"),
        person_doc("Bert Stage", "https://example.org/people/bert"),
        person_doc("Aliased", alias),
    )
    before = await counts(db_engine)

    view = await staged_import(curated, editor, content)

    after = await counts(db_engine)
    for model in COUNTED:
        assert after[model.__tablename__] == before[model.__tablename__], model.__tablename__
    assert after["edit_batches"] == before["edit_batches"] + 1
    assert after["edit_batch_items"] == before["edit_batch_items"] + 3
    assert (view["kind"], view["status"], view["selected"]) == ("import", "staged", 3)

    def broken(_batch_id: UUID, _entry: Any) -> dict[str, Any]:
        raise RuntimeError("injected before the insert")

    monkeypatch.setattr(importing, "_row", broken)
    s = services(curated)
    with pytest.raises(RuntimeError):
        await stage_import(
            "jsonld",
            source(content),
            current_user(editor),
            mapping=None,
            sessions=s.sessions,
            settings=s.settings,
        )
    assert await counts(db_engine) == after


# -- 6 ------------------------------------------------------------------------------------------


def _node_ids(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        identifier = value.get("id")
        if isinstance(identifier, str) and NODE_PATH in identifier:
            found.append(identifier)
        for item in value.values():
            found.extend(_node_ids(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_node_ids(item))
    return found


async def test_create_items_get_fresh_uuid7_ids_and_documents_in_their_namespace(
    curated: Curated, editor: Caller
) -> None:
    foreign = "https://example.org/objects/42"
    content = jsonl(
        person_doc("Carla Ids"),
        person_doc(
            "Dora Ids",
            foreign,
            identified_by=[
                {"id": f"{foreign}/node/{NODE}", "type": "Name", "content": "Dora Ids"},
                {"type": "Identifier", "content": "D-1"},
            ],
        ),
        person_doc("Emil Ids"),
    )

    first = await import_items(
        curated, editor, (await staged_import(curated, editor, content))["id"]
    )
    second = await import_items(
        curated, editor, (await staged_import(curated, editor, content))["id"]
    )

    ids = [UUID(item["record_id"]) for item in first]
    assert all(record_id.version == 7 for record_id in ids)
    assert len(set(ids)) == 3
    base = services(curated).settings.base_uri
    for item in first:
        uri = record_uri(UUID(item["record_id"]), base_uri=base)
        assert item["record"]["id"] == uri
        nodes = _node_ids(item["record"])
        assert nodes, item["seq"]  # every embedded node got an IRI
        assert all(node.startswith(f"{uri}{NODE_PATH}") for node in nodes), nodes
    assert not any(foreign in node for item in first for node in _node_ids(item["record"]))
    assert not {item["record_id"] for item in first} & {item["record_id"] for item in second}


# -- 7 ------------------------------------------------------------------------------------------

KINDS = [
    "no_id",
    "foreign",
    "existing_local",
    "local_without_record",
    "node_iri",
    "alias",
    "repeat",
]


@pytest.mark.parametrize("case", KINDS)
async def test_jsonld_ids_decide_the_kind(
    case: str, curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    existing_id, existing_uri = await published_person(curated, editor, f"Existing {case}")
    foreign = f"https://example.org/people/{case}"
    given: dict[str, str | None] = {
        "no_id": None,
        "foreign": foreign,
        "existing_local": existing_uri,
        "local_without_record": new_uri(),
        "node_iri": f"{new_uri()}{NODE_PATH}01a2434e-e8bb-7375-a9a1-2b6629a45a3a",
        "alias": f"https://old.example.org/people/{case}",
        "repeat": foreign,
    }
    if case == "alias":
        await add_alias(db_engine, str(given["alias"]), existing_id)
    documents = [
        person_doc(
            "Kind Item",
            given[case],
            identified_by=[
                {"id": f"{foreign}/node/{NODE}", "type": "Name", "content": "Kind Item"}
            ],
        )
    ]
    if case == "repeat":
        documents.append(person_doc("Kind Item Again", foreign))
    view = await staged_import(curated, editor, jsonl(*documents))
    items = await import_items(curated, editor, view["id"])
    item = items[-1]

    if case == "no_id":
        assert (item["kind"], item["source_uri"], item["decision"]) == ("create", None, "create")
    elif case == "foreign":
        assert (item["kind"], item["source_uri"]) == ("create", foreign)
        equivalents = [entry["id"] for entry in item["record"]["equivalent"]]
        assert equivalents.count(foreign) == 1
        nodes = _node_ids(item["record"])
        assert not any(node.startswith(foreign) for node in nodes)
        assert item["record"]["identified_by"][0]["id"].startswith(item["record"]["id"] + NODE_PATH)
    elif case == "alias":
        assert (item["kind"], item["decision"], item["duplicate_of"]) == (
            "create",
            "link",
            existing_uri,
        )
        assert [c["reason"] for c in item["candidates"]] == ["alias"]
        refused = await decide(curated, editor, view["id"], {"seq": 0, "decision": "create"})
        assert (refused.status_code, refused.json()["code"]) == (422, errors.IMPORT_BAD_DECISION)
        assert refused.json()["params"]["reason"] == "alias"
    elif case == "repeat":
        assert items[0]["kind"] == "create" and codes(items[0]) == []
        assert item["kind"] == "invalid"
        assert item["diagnostics"][0]["code"] == errors.ITEM_REPEATED
        assert item["diagnostics"][0]["params"] == {"id": foreign, "first_seq": 0}
    else:
        reason = {
            "existing_local": "jsonld_update",
            "local_without_record": "local_id",
            "node_iri": "node_iri",
        }[case]
        assert (item["kind"], item["record_id"], item["record"]) == ("invalid", None, None)
        (diagnostic,) = item["diagnostics"]
        assert diagnostic["code"] == errors.ITEM_BAD_ID
        assert diagnostic["params"] == {"id": given[case], "reason": reason}


# -- 8 ------------------------------------------------------------------------------------------


def _deep(depth: int) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "LinguisticObject", "content": "x"}
    for _ in range(depth):
        node = {"type": "LinguisticObject", "referred_to_by": [node]}
    return node


async def test_bad_items_carry_codes_not_prose(curated: Curated, editor: Caller) -> None:
    from lae.crdt.projectable import MAX_DOCUMENT_DEPTH

    s = services(curated)
    settings = s.settings.model_copy(update={"import_max_record_bytes": 4000})
    lines = [
        b"{not json",
        b"[1, 2]",
        json.dumps({"_label": "no type"}).encode(),
        json.dumps({**person_doc("Banana"), "type": "Banana"}).encode(),
        json.dumps({**person_doc("Unprojectable"), "_order": 1}).encode(),
        json.dumps({**person_doc("Deep"), "referred_to_by": [_deep(MAX_DOCUMENT_DEPTH)]}).encode(),
        json.dumps(
            {
                **person_doc("Big"),
                "referred_to_by": [{"type": "LinguisticObject", "content": "x" * 5000}],
            }
        ).encode(),
        json.dumps(person_doc("Fine Item")).encode(),
    ]
    batch_id = await stage_import(
        "jsonld",
        source(b"\n".join(lines)),
        current_user(editor),
        mapping=None,
        sessions=s.sessions,
        settings=settings,
    )
    items = await import_items(curated, editor, batch_id)

    found = [
        (item["kind"], item["diagnostics"][0]["code"], item["diagnostics"][0]["params"])
        for item in items[:-1]
    ]
    assert found == [
        ("invalid", errors.ITEM_NOT_A_RECORD, {"reason": "json"}),
        ("invalid", errors.ITEM_NOT_A_RECORD, {"reason": "not_object"}),
        ("invalid", errors.ITEM_NOT_A_RECORD, {"reason": "no_type"}),
        ("invalid", errors.ITEM_UNKNOWN_CLASS, {"type": "Banana"}),
        ("invalid", errors.ITEM_UNPROJECTABLE, {"reason": "LAE-PROJ-001"}),
        ("invalid", errors.ITEM_TOO_LARGE, {"max_depth": MAX_DOCUMENT_DEPTH}),
        ("invalid", errors.ITEM_TOO_LARGE, {"max_bytes": 4000}),
    ]
    for item in items[:-1]:
        assert len(item["diagnostics"]) == 1
        assert item["diagnostics"][0]["severity"] == "violation"
    assert (items[-1]["kind"], codes(items[-1])) == ("create", [])
    assert [item["source"] for item in items] == [f"items.jsonl:{n}" for n in range(1, 9)]


# -- review of #267: what PostgreSQL cannot give back ---------------------------------------------


def test_unstorable_names_nul_characters_and_numbers_out_of_range() -> None:
    from lae.batch.sources import NUMBER_MAX, NUMBER_MIN, unstorable

    fine = {"a": ["text", 0, -1.5, 1e19, NUMBER_MAX, NUMBER_MIN, True, None, {"b": "\u0001"}]}
    assert unstorable(fine) is None
    assert unstorable({"a": [{"b": "x\x00y"}]}) == "nul"
    assert unstorable({"k\x00": 1}) == "nul"
    for number in (NUMBER_MAX + 1, NUMBER_MIN - 1, 1e30, -1e30, float("inf"), float("nan")):
        assert unstorable({"a": [{"value": number}]}) == "number_range", number
    deep: Any = "x\x00"
    for _ in range(5000):  # iterative: no RecursionError
        deep = [deep]
    assert unstorable(deep) == "nul"


def _measured(name: str, value: str) -> bytes:
    """A ``HumanMadeObject`` line whose dimension's ``value`` is the JSON number ``value``."""
    document = {
        **person_doc(name),
        "type": "HumanMadeObject",
        "dimension": [
            {
                "type": "Dimension",
                "value": "@@",
                "unit": {"id": "http://vocab.getty.edu/aat/300379098", "type": "MeasurementUnit"},
            }
        ],
    }
    return json.dumps(document).replace('"@@"', value).encode()


async def test_items_postgres_cannot_give_back_are_invalid_and_the_rest_is_committed(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """A ``\\u0000`` failed the staging queries (500, nothing staged for the whole file). A number
    beyond 64 bits staged, came back from ``jsonb`` as an integer ``orjson`` cannot write, and
    failed every commit of its chunk: the batch stayed ``staged`` for ever with its earlier
    chunks written and no way to revert them. A ``type`` that is a list failed the check."""
    listed_type = person_doc(
        "Typed Oddly",
        classified_as=[{"id": "http://vocab.getty.edu/aat/300033618", "type": ["Type"]}],
    )
    lines = [
        json.dumps(person_doc("Nul\x00 Name")).encode(),
        json.dumps(person_doc("Nul Id", "https://example.org/nul/\x00")).encode(),
        json.dumps({**person_doc("Nul Key"), "k\x00": 1}).encode(),
        _measured("Wide Thing", "1e30"),
        _measured("Huge Thing", "123456789012345678901234567890"),
        _measured("Negative Thing", "-1e19"),
        json.dumps(listed_type).encode(),
        _measured("Largest Thing", "18446744073709551615"),
        json.dumps(person_doc("Fine Storable")).encode(),
    ]
    before = await counts(db_engine)

    view = await staged_import(curated, editor, b"\n".join(lines) + b"\n")

    batch_id = view["id"]
    items = await import_items(curated, editor, batch_id)
    found = [(item["kind"], codes(item), item["diagnostics"][0]["params"]) for item in items[:6]]
    assert found == [
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "nul"}),
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "nul"}),
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "nul"}),
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "number_range"}),
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "number_range"}),
        ("invalid", [errors.ITEM_NOT_A_RECORD], {"reason": "number_range"}),
    ]
    # A list as ``type`` is validation's to report (a violation), not a failure of the check.
    assert items[6]["kind"] == "create"
    assert items[6]["diagnostics"][0]["code"].startswith("LAE-SCHEMA-")
    assert items[6]["diagnostics"][0]["severity"] == "violation"
    # The largest number that comes back as it went in is staged.
    assert items[7]["kind"] == "create"
    assert items[7]["record"]["dimension"][0]["value"] == 18446744073709551615
    assert (items[8]["kind"], codes(items[8])) == ("create", [])

    result = await commit_reviewed(curated, editor, batch_id, accept_warnings=True)

    assert result["status"] == "committed"
    assert items[8]["record_id"] in result["written"]
    outcomes = {refused["params"]["seq"]: refused["code"] for refused in result["refused"]}
    assert [outcomes[seq] for seq in range(6)] == [errors.OUTCOME_INVALID] * 6
    after = await counts(db_engine)
    assert after["records"] - before["records"] == len(result["written"])


async def test_csv_cells_postgres_cannot_give_back_make_the_row_invalid(
    curated: Curated, editor: Caller
) -> None:
    mapping = (
        "class: HumanMadeObject\ncolumns:\n  Title: title\n"
        '  Height: {slot: dimensions, unit: "http://vocab.getty.edu/aat/300379098"}\n'
    )
    content = b"Title,Height\nNul\x00 thing,10\nWide thing,1e30\nFine thing,10\n"

    view = await staged_import(curated, editor, content, fmt="csv", mapping=mapping)

    items = await import_items(curated, editor, view["id"])
    assert [(item["kind"], item["source"]) for item in items] == [
        ("invalid", "row 1"),
        ("invalid", "row 2"),
        ("create", "row 3"),
    ]
    assert [item["diagnostics"][0]["params"] for item in items[:2]] == [
        {"reason": "nul"},
        {"reason": "number_range"},
    ]
    result = await commit_reviewed(curated, editor, view["id"], accept_warnings=True)
    assert result["written"] == [items[2]["record_id"]] and result["status"] == "committed"


# -- 9 ------------------------------------------------------------------------------------------

LIMITS = [
    "too_large",
    "gzip_bomb",
    "not_utf8",
    "empty",
    "duplicate_header",
    "too_many",
    "header_only",
    "nul_in_header",
    "nul_in_name",
    "nul_in_mapping",
]


@pytest.mark.parametrize("case", LIMITS)
async def test_request_level_limits_stage_nothing(
    case: str, curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    s = services(curated)
    settings = s.settings.model_copy(
        update={"import_max_bytes": 2000, "batch_record_limit": 10_000}
    )
    fmt, name, mapping = "jsonld", "items.jsonl", None
    if case == "too_large":
        content = jsonl(*[person_doc(f"Person {n}") for n in range(40)])
    elif case == "gzip_bomb":
        content, name = gzip.compress(b" " * 100_000 + b"\n"), "items.jsonl.gz"
        assert len(content) < 2000
    elif case == "not_utf8":
        content = b'{"type": "Person", "_label": "\xff\xfe"}\n'
    elif case == "empty":
        content = b"\n\n"
    elif case == "duplicate_header":
        fmt, name, mapping = "csv", "items.csv", b"class: Person\ncolumns: {Name: names}\n"
        content = b"Name,Name\nA,B\n"
    elif case == "header_only":
        fmt, name, mapping = "csv", "items.csv", b"class: Person\ncolumns: {Name: names}\n"
        content = b"Name\n"
    elif case == "nul_in_header":
        fmt, name, mapping = "csv", "items.csv", b"class: Person\ncolumns: {Name: names}\n"
        content = b"Name,Other\x00\nA,B\n"
    elif case == "nul_in_name":
        content, name = jsonl(person_doc("Named")), "it\x00ems.jsonl"
    elif case == "nul_in_mapping":
        fmt, name = "csv", "items.csv"
        mapping = b'class: Person\ncolumns: {Name: {slot: names, language: "http://x/\\0"}}\n'
        content = b"Name\nA\n"
    else:
        settings = settings.model_copy(update={"import_max_bytes": 10_000_000})
        content = b'{"type":"Person"}\n' * 10_001
    expected = {
        "too_large": (413, errors.IMPORT_TOO_LARGE, {"max_bytes": 2000}),
        "gzip_bomb": (413, errors.IMPORT_TOO_LARGE, {"max_bytes": 2000}),
        "not_utf8": (422, errors.IMPORT_UNREADABLE, None),
        "empty": (422, errors.IMPORT_UNREADABLE, None),
        "duplicate_header": (422, errors.IMPORT_UNREADABLE, None),
        "too_many": (409, errors.TOO_MANY_RECORDS, {"limit": 10_000}),
        "header_only": (422, errors.IMPORT_UNREADABLE, None),
        "nul_in_header": (422, errors.IMPORT_UNREADABLE, None),
        "nul_in_name": (422, errors.IMPORT_UNREADABLE, None),
        "nul_in_mapping": (422, errors.IMPORT_BAD_MAPPING, None),
    }[case]
    before = await counts(db_engine)

    with pytest.raises(ApiError) as raised:
        await stage_import(
            fmt,  # type: ignore[arg-type]
            source(content, name),
            current_user(editor),
            mapping=mapping,
            sessions=s.sessions,
            settings=settings,
        )

    assert (raised.value.status_code, raised.value.code) == expected[:2]
    if expected[2] is not None:
        assert raised.value.params == expected[2]
    else:
        reason = {
            "not_utf8": "encoding",
            "empty": "empty",
            "duplicate_header": "header",
            "header_only": "empty",
            "nul_in_header": "header",
            "nul_in_name": "suffix",
            "nul_in_mapping": "yaml",
        }[case]
        assert raised.value.params["reason"] == reason
        assert "\x00" not in str(raised.value.params)
    assert await counts(db_engine) == before


# -- 10 -----------------------------------------------------------------------------------------


async def _label_row(
    engine: AsyncEngine, uri: str, kind: str, label: str, source_name: str, usage: int
) -> None:
    async with AsyncSession(engine) as session:
        session.add(
            EntityLabel(
                uri=uri,
                type=kind,
                labels={"en": label},
                default_label=label,
                source=source_name,
                status=EntityLabelStatus.PUBLISHED,
                usage_count=usage,
            )
        )
        await session.commit()


async def test_duplicates_are_exact_label_matches_of_the_same_class(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, index: IndexClient
) -> None:
    label = "Rembrandt van Rijn"
    _, local = await published_person(curated, editor, label)
    await published_person(curated, editor, "Rembrandt")
    await _label_row(db_engine, "http://vocab.getty.edu/aat/3000999", "Type", label, "aat", 900)
    ulan = [f"http://vocab.getty.edu/ulan/50000{n}" for n in range(6)]
    for n, uri in enumerate(ulan):
        await _label_row(db_engine, uri, "Person", label.upper(), "ulan", 10 * n)
    index.queries.clear()

    view = await staged_import(
        curated,
        editor,
        jsonl(person_doc("  REMBRANDT   van  rijn "), person_doc("Nobody Like This")),
    )
    items = await import_items(curated, editor, view["id"])

    assert index.queries == []  # staging asked QLever nothing
    found = items[0]["candidates"]
    assert [c["uri"] for c in found] == [local, ulan[5], ulan[4], ulan[3], ulan[2]]
    assert {c["type"] for c in found} == {"Person"}
    assert [c["source"] for c in found] == ["local", "ulan", "ulan", "ulan", "ulan"]
    assert {c["reason"] for c in found} == {"label"}
    assert (items[0]["decision"], items[0]["duplicate_of"]) == ("skip", local)
    assert (items[1]["candidates"], items[1]["decision"]) == ([], "create")
    assert view["import_summary"]["duplicates"] == 1

    # The reader's language (contract 1.19c §2.1); one that is gone keeps the label it had.
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(EntityLabel)
            .where(EntityLabel.uri == ulan[5])
            .values(labels={"en": label, "nl": "Rembrandt Harmensz."})
        )
        await session.execute(delete(EntityLabel).where(EntityLabel.uri == ulan[4]))
        await session.commit()
    for language, shown in (("nl", "Rembrandt Harmensz."), ("en", label)):
        page = await curated.client.get(
            f"/api/batches/{view['id']}/items",
            headers={**editor.headers, "Accept-Language": language},
        )
        labels = {c["uri"]: c["label"] for c in page.json()["items"][0]["candidates"]}
        assert (labels[ulan[5]], labels[ulan[4]]) == (shown, label.upper())


# -- 11 -----------------------------------------------------------------------------------------


def src(name: str) -> str:
    return f"https://example.org/units/{name}"


async def test_units_are_connected_components_of_references_between_new_items(
    curated: Curated, editor: Caller
) -> None:
    await published_person(curated, editor, "Ferdinand Unit")  # F is a probable duplicate
    group = {"type": "Group"}
    documents = [
        person_doc("Anna Unit", src("a"), member_of=[{"id": src("b"), **group}]),
        group_doc("Bert Unit", src("b")),
        person_doc("Carl Unit", src("c"), member_of=[{"id": src("b"), **group}]),
        person_doc("Dora Unit", src("d")),
        person_doc("Emil Unit", src("e"), equivalent=[{"id": src("f"), "type": "Person"}]),
        person_doc("Ferdinand Unit", src("f")),
    ]
    view = await staged_import(curated, editor, jsonl(*documents))
    items = await import_items(curated, editor, view["id"])

    assert [item["unit"] for item in items] == [0, 0, 0, 3, 4, None]
    assert items[5]["decision"] == "skip"
    assert all(codes(item) == [] for item in items), [codes(item) for item in items]

    chain = [
        person_doc(
            f"Chain {n}",
            src(f"chain-{n}"),
            equivalent=[{"id": src(f"chain-{n + 1}"), "type": "Person"}] if n < 200 else [],
        )
        for n in range(201)
    ]
    big = await import_items(
        curated, editor, (await staged_import(curated, editor, jsonl(*chain)))["id"]
    )
    for item in big:
        assert codes(item) == [errors.ITEM_UNIT_TOO_LARGE], item["seq"]
        assert item["diagnostics"][0]["params"] == {"size": 201, "limit": 200}
        assert item["unit"] == 0


# -- 12 -----------------------------------------------------------------------------------------


async def test_staged_diagnostics_are_the_commit_checks_diagnostics(
    curated: Curated, editor: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    documents = [
        # The Group class of "b" is known only from b's own document (another member).
        person_doc("Anna Same", src("same-a"), member_of=[{"id": src("same-b"), "type": "Group"}]),
        group_doc("Bert Same", src("same-b")),
        # A Person cited as a Group: a violation, the same at staging and at commit.
        person_doc("Carl Same", src("same-c"), member_of=[{"id": src("same-d"), "type": "Group"}]),
        person_doc("Dora Same", src("same-d")),
        person_doc(
            "Emil Same", classified_as=[{"id": "http://example.org/a b", "type": "Type"}]
        ),  # a warning
    ]
    view = await staged_import(curated, editor, jsonl(*documents))
    stored = {
        item["seq"]: item["diagnostics"] for item in await import_items(curated, editor, view["id"])
    }
    assert stored[0] == [] and stored[1] == []
    assert any(d["severity"] == "violation" for d in stored[2])
    assert any(d["severity"] == "warning" for d in stored[4])
    seen: dict[int, list[dict[str, Any]]] = {}
    real = import_commit.check_items

    async def spy(*args: Any, **kwargs: Any) -> Any:
        found = await real(*args, **kwargs)
        for seq, result in found.items():
            assert isinstance(result, CheckedItem), result
            seen[seq] = [d.model_dump(mode="json") for d in result.diagnostics]
        return found

    monkeypatch.setattr(import_commit, "check_items", spy)

    await commit_reviewed(curated, editor, view["id"], accept_warnings=True)

    assert seen == stored


# -- 13 -----------------------------------------------------------------------------------------


async def test_decisions_recheck_the_items_they_affect_and_change_the_digest(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    painter = "http://vocab.getty.edu/ulan/500777001"
    await _label_row(db_engine, painter, "Person", "Bert Decided", "ulan", 3)
    documents = [
        # Cites item b as a Group: right while b is an unknown external entity (skipped),
        # wrong once b's class is known to be Person (linked, or created as a member).
        person_doc("Anna Decided", src("dec-a"), member_of=[{"id": src("dec-b"), "type": "Group"}]),
        person_doc("Bert Decided", src("dec-b")),
        person_doc("Carl Decided", src("dec-c")),
    ]
    view = await staged_import(curated, editor, jsonl(*documents))
    batch_id = view["id"]
    items = await import_items(curated, editor, batch_id)
    assert (items[1]["decision"], items[1]["duplicate_of"]) == ("skip", painter)
    assert items[0]["diagnostics"] == []
    digests = [view["review_digest"]]

    documents_seen: list[NewDocument] = []
    real = importing.check_new_bundle

    async def spy(documents: Any, **kwargs: Any) -> Any:
        documents_seen.extend(documents)
        return await real(documents, **kwargs)

    monkeypatch.setattr(importing, "check_new_bundle", spy)
    linked = await decide(curated, editor, batch_id, {"seq": 1, "decision": "link"})
    assert linked.status_code == 200, linked.text
    digests.append(linked.json()["review_digest"])
    items = await import_items(curated, editor, batch_id)
    assert (items[1]["decision"], items[1]["duplicate_of"], items[1]["unit"]) == (
        "link",
        painter,
        None,
    )
    (anna,) = [d for d in documents_seen if d.record_id == UUID(items[0]["record_id"])]
    assert anna.jsonld["member_of"][0]["id"] == painter  # resolved to duplicate_of
    assert [d["code"] for d in items[0]["diagnostics"]] == ["LAE-SHACL-022"]  # the mismatch
    assert items[0]["diagnostics"][0]["params"]["value"] == painter
    assert items[2]["diagnostics"] == []  # not affected, not rechecked
    assert all(d.record_id != UUID(items[2]["record_id"]) for d in documents_seen)

    created = await decide(curated, editor, batch_id, {"seq": 1, "decision": "create"})
    assert created.status_code == 200, created.text
    digests.append(created.json()["review_digest"])
    items = await import_items(curated, editor, batch_id)
    assert items[0]["unit"] == items[1]["unit"] == 0
    assert [d["code"] for d in items[0]["diagnostics"]] == ["LAE-SHACL-022"]
    assert items[0]["diagnostics"][0]["params"]["value"] == items[1]["record"]["id"]
    assert len(set(digests)) == 3
    assert digests[-1] == (await batch_view(curated, editor, batch_id))["review_digest"]

    unchanged = await import_items(curated, editor, batch_id)
    for request, reason in [
        ({"seq": 99, "decision": "skip"}, "unknown_seq"),
        (
            {"seq": 1, "decision": "link", "duplicate_of": "http://elsewhere.example/x"},
            "not_candidate",
        ),
        ({"seq": 2, "decision": "link"}, "no_candidates"),
    ]:
        refused = await decide(curated, editor, batch_id, {"seq": 2, "decision": "skip"}, request)
        assert (refused.status_code, refused.json()["code"]) == (422, errors.IMPORT_BAD_DECISION)
        assert refused.json()["params"]["reason"] == reason
    invalid = await staged_import(curated, editor, jsonl({"_label": "no type"}))
    refused = await decide(curated, editor, invalid["id"], {"seq": 0, "decision": "skip"})
    assert refused.json()["params"]["reason"] == "not_create"
    alias_uri = "https://old.example.org/decided/1"
    _, someone = await published_person(curated, editor, "Aliased Decided")
    async with AsyncSession(db_engine) as session:
        someone_id = await session.scalar(select(Record.id).where(Record.uri == someone))
    assert someone_id is not None
    await add_alias(db_engine, alias_uri, someone_id)
    aliased = await staged_import(curated, editor, jsonl(person_doc("Aliased Decided", alias_uri)))
    refused = await decide(curated, editor, aliased["id"], {"seq": 0, "decision": "skip"})
    assert refused.json()["params"]["reason"] == "alias"
    # Nothing changed by the refused requests (all entries or none).
    assert await import_items(curated, editor, batch_id) == unchanged
    assert (await batch_view(curated, editor, batch_id))["review_digest"] == digests[-1]
