"""What an address stands for (contract 1.19c §2.2; issue #368, 1 of 6).

``data/equivalents_cases.json`` is shared with ``frontend/src/vocab/concepts.test.ts``: both must
give the same addresses for the same reference. Here its records are also written to the database,
so that what the cases take as known is what the lookups find.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.entities import DESCRIPTION_TYPES
from lae.autocomplete.store import driver_connection
from lae.db.migrate import downgrade, upgrade
from lae.db.models import Record, RecordAlias, RecordStatus
from lae.labels.langtags import AAT_LANGUAGE_TAGS
from lae.validation.repeats import repeated_concepts
from lae.vocab import recognised
from lae.vocab.equivalents import (
    MAX_SAME,
    NOTHING_KNOWN,
    addresses,
    concept_key,
    load_equivalents,
    load_same,
    naming_sql,
    spellings,
    stands_for,
)
from lae.vocab.loader import VOCAB_DIR
from lae.vocab.recognised import RECOGNISED, RecognisedConcepts, load_recognised
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served, serve_app
from tests.conftest import _asyncpg_dsn, _create_database, _drop_database

DATA: dict[str, Any] = json.loads(
    (Path(__file__).parent / "data" / "equivalents_cases.json").read_text()
)
KNOWN = {uri: frozenset(found) for uri, found in DATA["known"].items()}
RECOGNISED_KNOWN = {uri: frozenset(found) for uri, found in DATA["recognised_known"].items()}
WANTED = frozenset(map(concept_key, DATA["wanted"]))
CASES = [pytest.param(case, id=case["name"]) for case in DATA["cases"]]
SRC = Path(__file__).resolve().parents[2] / "src" / "lae"
INDEX = "ix_records_concept_equivalents"

AAT = recognised.AAT
ENGLISH, FRENCH = f"{AAT}300388277", f"{AAT}300388306"


# -- the pure functions ----------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES)
def test_what_a_reference_stands_for(case: dict[str, Any]) -> None:
    assert list(addresses(case["reference"], KNOWN)) == case["addresses"]
    assert stands_for(case["reference"], WANTED, KNOWN) == case["stands_for"]
    # The short list of the records that matter gives the same answer.
    assert stands_for(case["reference"], WANTED, RECOGNISED_KNOWN) == case["stands_for"]


def test_nothing_known_leaves_the_reference_itself() -> None:
    local = {"id": "https://ex.org/id/english"}
    assert stands_for(local, WANTED, NOTHING_KNOWN) is None
    stated = {**local, "equivalent": [{"id": ENGLISH}]}
    assert stands_for(stated, WANTED, NOTHING_KNOWN) == concept_key(ENGLISH)


@pytest.mark.parametrize("uri", ["http://x.test/1", ENGLISH, "aat:300388277", "urn:x", "x", ""])
def test_every_spelling_has_the_same_key(uri: str) -> None:
    found = spellings(uri)
    assert uri in found and {concept_key(one) for one in found} == {concept_key(uri)}
    assert spellings(concept_key(uri)) == found


def test_a_repeat_in_the_aat_spelling_is_a_repeat() -> None:
    """``LAE-RULE-006`` compares by the same key."""
    document = {"classified_as": [{"id": ENGLISH}, {"id": "aat:300388277"}]}
    assert [item.path for item in repeated_concepts(document, NOTHING_KNOWN)] == [
        "/classified_as/1"
    ]


# -- the list --------------------------------------------------------------------------------------


def test_the_list_is_the_shared_one_and_has_no_repeats() -> None:
    """``concepts.test.ts`` compares the shared list with the addresses the editor uses."""
    assert sorted(RECOGNISED) == DATA["recognised"]
    assert len(set(RECOGNISED)) == len(RECOGNISED) == len(AAT_LANGUAGE_TAGS) + 15


def test_the_list_agrees_with_what_the_server_uses() -> None:
    assert recognised.DESCRIPTION_TYPES == tuple(f"{AAT}{one}" for one in DESCRIPTION_TYPES)
    value_sets = yaml.safe_load((VOCAB_DIR / "identifier_types.yaml").read_text())["value_sets"]
    unique = {
        term["uri"]
        for value_set in value_sets
        for term in value_set["terms"]
        if term.get("flags", {}).get("unique")
    }
    assert set(recognised.UNIQUE_IDENTIFIER_TYPES) == unique


WRITTEN_ONLY = {
    "300215302": "introspect.classify, Digital Image",
    "300264578": "introspect.classify, Web Page",
}
"""AAT ids of the server's code that are put into records and compared with nothing."""


def _aat_ids_in_strings(source: str) -> Iterator[str]:
    """The AAT ids that are a string of the code, alone or as an address; not in docstrings."""
    tree = ast.parse(source)
    docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) not in docstrings:
            if isinstance(node.value, str):
                found = re.fullmatch(r"(?:\S*(?:/aat/|aat:))?(300\d{6})", node.value)
                yield from found.groups() if found else ()


def test_no_address_in_the_code_is_missing_from_the_list() -> None:
    listed = {uri.removeprefix(AAT) for uri in RECOGNISED}
    found = {
        one: path.relative_to(SRC)
        for path in SRC.rglob("*.py")
        for one in _aat_ids_in_strings(path.read_text())
    }
    assert {one: path for one, path in found.items() if one not in listed} == {
        one: path for one, path in found.items() if one in WRITTEN_ONLY
    }


# -- the lookups -----------------------------------------------------------------------------------


async def put(session: AsyncSession, entry: dict[str, Any]) -> Record:
    data = {"id": entry["uri"], "type": entry["type"], "equivalent": entry["equivalent"]}
    record = Record(
        uri=entry["uri"],
        type=entry["type"],
        status=RecordStatus(entry.get("status", "active")),
        version=entry.get("version", 1),
        etag="e",
        data=data,
        context_version=1,
    )
    session.add(record)
    await session.flush()
    for alias in entry.get("aliases", ()):
        session.add(RecordAlias(alias_uri=alias, record_id=record.id, source="test"))
    await session.flush()
    return record


@pytest.fixture
async def stored(db_session: AsyncSession) -> AsyncSession:
    """A session that sees the records of the shared cases."""
    for entry in DATA["records"]:
        await put(db_session, entry)
    return db_session


async def recognised_in(session: AsyncSession) -> RecognisedConcepts:
    return await load_recognised(await driver_connection(session))


async def test_the_lookups_find_what_the_cases_take_as_known(stored: AsyncSession) -> None:
    published = [entry for entry in DATA["records"] if entry["version"] > 0]
    asked = {uri for entry in published for uri in (entry["uri"], *entry["aliases"])}
    assert await load_equivalents(stored, asked) == KNOWN
    found = await recognised_in(stored)
    assert {uri: named for uri, named in found.known.items() if uri in asked} == RECOGNISED_KNOWN
    assert "https://ex.org/id/unpublished" not in found.known


async def test_the_digest_is_of_languages_and_primary_name(db_session: AsyncSession) -> None:
    async def digest() -> str:
        return (await recognised_in(db_session)).label_digest

    none = await digest()
    local = {"uri": "https://ex.org/id/a", "type": "Language", "equivalent": [{"id": ENGLISH}]}
    record = await put(db_session, local)
    english = await digest()
    assert english != none and len(english) == 64

    # Other concepts, other addresses and another spelling change no label.
    provenance = {"id": recognised.PROVENANCE_ACTIVITY}
    await put(db_session, {**local, "uri": "https://ex.org/id/b", "equivalent": [provenance]})
    assert await digest() == english
    secure = {"id": ENGLISH.replace("http:", "https:")}
    record.data = {**record.data, "equivalent": [{"id": "http://x.test/en"}, secure]}
    await db_session.flush()
    assert await digest() == english

    record.data = {**record.data, "equivalent": [{"id": FRENCH}]}
    await db_session.flush()
    assert await digest() not in (english, none)


async def test_the_addresses_of_the_same_concept(stored: AsyncSession) -> None:
    ex = "https://ex.org/id/"
    secure = ENGLISH.replace("http:", "https:")
    asked = [secure, f"{ex}english-2", f"{ex}chain", "https://other.test/9"]
    found = await load_same(stored, asked)
    named_by = {f"{ex}english", "https://lux.test/english", f"{ex}english-2", f"{ex}two"}
    assert found == {
        secure: named_by,
        f"{ex}english-2": (named_by - {f"{ex}english-2"}) | {ENGLISH},
        # An address it names is a record here: that record's other addresses are the same record.
        f"{ex}chain": {f"{ex}english", "https://lux.test/english"},
    }
    assert await load_same(stored, []) == {}
    with pytest.raises(ValueError, match="at most"):
        await load_same(stored, [f"urn:{n}" for n in range(MAX_SAME + 1)])


# -- the index -------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["force_custom_plan", "force_generic_plan"])
async def test_the_lookup_uses_the_index(db_session: AsyncSession, mode: str) -> None:
    conn = await driver_connection(db_session)
    async with conn.transaction():
        await conn.execute(
            "INSERT INTO records (id, uri, type, version, etag, data, context_version) "
            "SELECT gen_random_uuid(), 'https://ex.org/plan/' || n, "
            "  CASE WHEN n % 2 = 0 THEN 'Type' ELSE 'Person' END, 1, 'e', jsonb_build_object("
            "  'equivalent', jsonb_build_array(jsonb_build_object('id', 'urn:x:' || n))), 1 "
            "FROM generate_series(1, 6000) AS n"
        )
        await conn.execute("ANALYZE records")
        await conn.execute(f"SET LOCAL plan_cache_mode = {mode}")
        await conn.execute(f"PREPARE planned (text[]) AS {naming_sql('$1')}")
        try:
            plan = await conn.fetchval("EXPLAIN (FORMAT JSON) EXECUTE planned (ARRAY['urn:x:2'])")
            rows = await conn.fetch("EXECUTE planned (ARRAY['urn:x:2', 'urn:x:3'])")
        finally:
            await conn.execute("DEALLOCATE planned")
    assert f'"Index Name": "{INDEX}"' in json.dumps(plan), plan
    assert [row["uri"] for row in rows] == ["https://ex.org/plan/2"]


def test_migration_0021_up_down_up(db_url: str) -> None:
    """Also over what a stopped run left behind: an index of that name that is not valid."""
    url = make_url(db_url)
    assert url.database is not None
    empty = url.set(database=url.database.removesuffix("_test") + "_m0021_test")
    empty_url = empty.render_as_string(hide_password=False)

    def run(action: Callable[[asyncpg.Connection], Awaitable[Any]]) -> Any:
        async def connected() -> Any:
            conn = await asyncpg.connect(_asyncpg_dsn(empty))
            try:
                return await action(conn)
            finally:
                await conn.close()

        return asyncio.run(connected())

    async def valid(conn: asyncpg.Connection) -> Any:
        return await conn.fetchval(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass($1)", INDEX
        )

    async def definition(conn: asyncpg.Connection) -> Any:
        return await conn.fetchval("SELECT pg_get_indexdef(to_regclass($1))", INDEX)

    async def leave_an_invalid_one(conn: asyncpg.Connection) -> None:
        await conn.execute(f"CREATE INDEX {INDEX} ON records (type)")
        await conn.execute(
            "UPDATE pg_index SET indisvalid = false WHERE indexrelid = to_regclass($1)", INDEX
        )

    asyncio.run(_drop_database(empty))
    asyncio.run(_create_database(empty))
    try:
        upgrade("0021", database_url=empty_url)
        assert run(valid) is True
        assert "fastupdate=off" in run(definition)
        downgrade("0020", database_url=empty_url)
        assert run(valid) is None
        run(leave_an_invalid_one)
        upgrade("0021", database_url=empty_url)
        assert run(valid) is True
    finally:
        asyncio.run(_drop_database(empty))


# -- the endpoint ----------------------------------------------------------------------------------


CONCEPTS = "/api/vocab/recognised-concepts"


@pytest.fixture
async def served(db_url: str) -> AsyncIterator[Served]:
    async with serve_app(db_url) as running:
        yield running


@pytest.fixture
async def viewer(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Viewer")


async def test_recognised_concepts_need_a_signed_in_user(served: Served) -> None:
    response = await served.client.get(CONCEPTS)
    assert response.status_code == 401
    assert response.json()["code"] == "LAE-AUTH-002"


async def test_recognised_concepts_until_one_changes(
    served: Served, viewer: dict[str, str], db_engine: AsyncEngine
) -> None:
    uri = "https://ex.org/id/recognised-endpoint"
    secure = ENGLISH.replace("http:", "https:")
    entry = {"uri": uri, "type": "Language", "equivalent": [{"id": secure}, {"id": ENGLISH}]}
    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        record = await put(session, entry)
        await session.commit()
        try:
            first = await served.client.get(CONCEPTS, headers=viewer)
            assert first.status_code == 200, first.text
            assert first.headers["cache-control"] == "private, no-cache"
            assert first.json()["known"][uri] == [ENGLISH, secure]
            held = {**viewer, "If-None-Match": first.headers["etag"]}
            cached = await served.client.get(CONCEPTS, headers=held)
            assert cached.status_code == 304 and cached.content == b""
            assert cached.headers["etag"] == first.headers["etag"]

            record.data = {**record.data, "equivalent": [{"id": FRENCH}]}
            await session.commit()
            changed = await served.client.get(CONCEPTS, headers=held)
            assert changed.status_code == 200
            assert changed.json()["known"][uri] == [FRENCH]
        finally:
            await session.delete(record)
            await session.commit()
