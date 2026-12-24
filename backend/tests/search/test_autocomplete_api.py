"""``GET /api/search/autocomplete`` (Step 1.13; issue #304, contract 2.20c §7 tests 9 to 22).

The names are written with ``put_label``, as a publish writes them; the application's network
refuses every request. That each write path keeps the names right is tested in
``tests/autocomplete/test_write_paths.py``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.autocomplete.facts import CLASS_CODES, NOT_AT_START
from lae.autocomplete.fold import FOLD_VERSION, fold_words
from lae.autocomplete.store import BUILDING
from lae.db.models import EntityLabelStatus, RecordStatus
from lae.search import autocomplete
from lae.search.common import MAX_QUERY_LENGTH
from tests.api.conftest import (
    BASE_URI,
    CRDT_WS_URL,
    INTERNAL_TOKEN,
    Network,
    auth_headers,
    id_of,
    insert_record,
    network,  # noqa: F401  (fixture)
    new_uri,
    titled_record,
)
from tests.auth.conftest import serve_app
from tests.autocomplete.support import ask, connect, found_uris, set_state
from tests.publish.conftest import caller, new_draft, person, publish
from tests.search.conftest import AAT, NoNetwork, put_label, serve, word

PATH = "/api/search/autocomplete"
PAINTINGS = f"{AAT}300033618"


@pytest.fixture
async def headers(db_engine: AsyncEngine) -> dict[str, str]:
    """A signed-in Viewer: autocomplete needs no permission beyond signing in."""
    return await auth_headers(db_engine, "Viewer")


@pytest.fixture
async def client(db_url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with serve(db_url) as running:
        yield running


def uri_of(key: str, name: str) -> str:
    return f"https://data.test/id/{key}-{name}"


# --- who may ask, and what ----------------------------------------------------------------------


async def test_anonymous_is_refused(client: httpx.AsyncClient) -> None:
    response = await client.get(PATH, params={"q": "rem"})
    assert response.status_code == 401
    assert response.json()["code"] == "LAE-AUTH-002"


@pytest.mark.parametrize("q", [None, "", "r", "  r  ", "x" * (MAX_QUERY_LENGTH + 1)])
async def test_a_query_of_the_wrong_length_is_refused(
    client: httpx.AsyncClient, headers: dict[str, str], q: str | None
) -> None:
    response = await client.get(PATH, params={} if q is None else {"q": q}, headers=headers)
    assert response.status_code == 422
    assert response.json() == {
        "code": "LAE-SEARCH-001",
        "path": PATH,
        "params": {"min_length": 2, "max_length": MAX_QUERY_LENGTH},
    }


async def test_an_unknown_type_is_refused(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await client.get(PATH, params={"q": "rem", "types": "Person,Name"}, headers=headers)
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "LAE-SEARCH-002"
    assert body["params"]["type"] == "Name"
    assert "Person" in body["params"]["allowed"]


async def test_limit(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    for n in range(5):
        await put_label(db_engine, uri_of(key, str(n)), "Person", f"{key}{'x' * n}")
    hits = await ask(client, headers, key, limit=3)
    assert [hit["label"] for hit in hits] == [key, f"{key}x", f"{key}xx"]
    too_many = await client.get(PATH, params={"q": key, "limit": 101}, headers=headers)
    assert too_many.status_code == 422


# --- what is found, and in which order ----------------------------------------------------------


async def test_ranking(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    """The start of a name before other words; there the most used, then the shorter, the URI."""
    key = word()
    rows = [
        ("inside", f"About {key}", 900),
        ("used", f"{key} much used and long", 120),
        ("short", f"{key} a", 3),
        ("tie-b", f"{key} bbb", 0),
        ("tie-a", f"{key} aaa", 0),
        ("long", f"{key} something longer", 0),
    ]
    for name, label, usage in rows:
        await put_label(db_engine, uri_of(key, name), "Type", label, usage_count=usage)
    expected = [uri_of(key, name) for name in ("used", "short", "tie-a", "tie-b", "long", "inside")]
    assert await found_uris(client, headers, key) == expected
    assert await found_uris(client, headers, key) == expected
    # The cut is made by length and age, before usage counts: the two best names of all.
    assert await found_uris(client, headers, key, limit=2) == [
        uri_of(key, "short"),
        uri_of(key, "tie-b"),
    ]


async def test_every_name_is_searched(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    """Also the names no label shows; the best of them ranks the entity."""
    key = word()
    one, two = uri_of(key, "one"), uri_of(key, "two")
    await put_label(db_engine, one, "Person", "Shown", names=[f"Also {key}", f"{key}"])
    await put_label(db_engine, two, "Person", f"{key} b")
    assert await found_uris(client, headers, key) == [one, two]


async def test_short_prefixes(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    """Each length has a statement of its own. (Letters and a class no other test uses.)"""
    names = {"a": "ξψωζ", "b": "Μια ξψωβ", "c": "ξψαβ", "d": "Ξ", "e": "ξβ"}
    for name, label in names.items():
        await put_label(db_engine, uri_of("greek", name), "Currency", label)

    async def letters(q: str) -> str:
        found = await found_uris(client, headers, q, types="Currency")
        return "".join(sorted(uri[-1] for uri in found))

    assert await letters("ΞΨ") == "abc"
    assert await letters("ξψω") == "ab"
    assert await letters("ξψωζ") == "a"
    assert await letters("ξψωζα") == ""
    assert await letters("ξ+") == "d"  # one letter: only as a whole word


async def test_several_words(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    rembrandt, geertje, okeeffe = (uri_of(key, name) for name in ("r", "g", "o"))
    await put_label(
        db_engine,
        rembrandt,
        "Person",
        f"Rembrandt van Rijn {key}",
        names=[f"Harmenszoon, {key}"],
    )
    await put_label(db_engine, geertje, "Person", f"Geertje Dircx, {key} model of Rembrandt")
    await put_label(db_engine, okeeffe, "Person", f"{key} Geórgia O’Keeffe")

    async def ids(q: str) -> list[str]:
        return await found_uris(client, headers, q, types="Person")

    assert await ids(f"rem van {key}") == [rembrandt]
    assert await ids(f"{key} van rijn REM") == [rembrandt]
    assert await ids(f"rembrandt v {key[:6]}") == [rembrandt]
    assert await ids(f"rembrandt {key}") == [rembrandt, geertje]
    # Words of two different names of one entity do not match together.
    assert await ids(f"harmenszoon rijn {key}") == []
    # Accents, apostrophes and punctuation do not matter, on either side.
    for q in (f"{key} georgia O'Keeffe", f"{key}, Geòrgia: o keeffe", f"O‘KEEF {key}"):
        assert await ids(q) == [okeeffe], q
    # Three letters are looked up, fewer only checked; none long enough: the start of a name.
    assert await ids(f"o ke {key}") == [okeeffe]


class Spy:
    """An ``asyncpg`` connection that counts what ``search_entities`` fetches."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.statements: list[str] = []
        self.fetched: list[int] = []

    async def fetch(self, statement: str, *args: Any) -> Any:
        self.statements.append(statement)
        self.fetched.append(args[2])
        return await self.conn.fetch(statement, *args)


async def test_step_two_only_when_needed(db_url: str, db_engine: AsyncEngine) -> None:
    key = word()
    for n in range(3):
        await put_label(db_engine, uri_of(key, str(n)), "Person", f"{key} van {n}")
    await put_label(db_engine, uri_of(key, "x"), "Person", f"Van {key}")
    person_code = [CLASS_CODES["Person"]]
    async with connect(db_url) as conn:
        spy = Spy(conn)
        search: Any = autocomplete.search_entities
        assert len(await search(spy, [key, "van"], person_code, 3)) == 3
        assert spy.statements == [autocomplete.NAME_START]
        found = await search(spy, [key, "van"], person_code, 4)
        assert spy.statements[1:] == [autocomplete.NAME_START, autocomplete.NAME_WORDS]
        # Found by both steps: the rank of the first stays.
        assert [rank >= NOT_AT_START for _, rank in found] == [False, False, False, True]
        spy.statements.clear()
        await search(spy, ["la", "co"], person_code, 100)
        assert spy.statements == [autocomplete.NAME_START]  # no word to look up
        spy.statements.clear()
        assert await search(spy, [], person_code, 20) == []
        assert spy.statements == []


async def test_typed_text_that_folds_longer_than_a_key(db_url: str, db_engine: AsyncEngine) -> None:
    """200 typed characters can fold to more than the 256 a key keeps (``ß`` is ``ss``). The typed
    key is cut as the stored one is, so the name still *starts with* the text."""
    key = word()
    typed = " ".join([key, *["ßßßß"] * 37])
    assert len(typed) <= MAX_QUERY_LENGTH
    words = fold_words(typed)
    assert len(" ".join(words)) > autocomplete.MAX_KEY_CHARS
    await put_label(db_engine, uri_of(key, "long"), "Person", f"{typed} and more")
    async with connect(db_url) as conn:
        [(_, rank)] = await autocomplete.search_entities(conn, words, [CLASS_CODES["Person"]], 20)
    assert rank < NOT_AT_START


async def test_many_names_do_not_crowd_out(
    client: httpx.AsyncClient, db_url: str, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    many = [f"{key} {n:03}" for n in range(200)]
    await put_label(db_engine, uri_of(key, "many"), "Person", f"{key}", names=many)
    others = {uri_of(key, str(n)) for n in range(20)}
    for uri in others:
        await put_label(db_engine, uri, "Person", f"{key} {uri[-20:]} and a long name after it")
    assert set(await found_uris(client, headers, key, limit=21)) == {*others, uri_of(key, "many")}
    # Several words: a row for each name, so the 200 names fill what is read at first.
    async with connect(db_url) as conn:
        spy: Any = Spy(conn)
        words = fold_words(f"{key} 0")
        await autocomplete.search_entities(spy, words, [CLASS_CODES["Person"]], 20)
        assert spy.fetched[:2] == [autocomplete.MIN_FETCH, autocomplete.WIDE_FETCH]
    for n in range(3):
        await put_label(db_engine, uri_of(key, f"k{n}"), "Person", f"{key} 0 {'x' * (30 + n)}")
    hits = await found_uris(client, headers, f"{key} 0")
    assert {uri_of(key, f"k{n}") for n in range(3)} <= set(hits)


async def test_classes(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    for type_name in ("Person", "Group", "Place", "Name"):
        await put_label(db_engine, uri_of(key, type_name), type_name, f"{key} x")

    async def types(q: str, **params: Any) -> list[str]:
        return sorted(hit["type"] for hit in await ask(client, headers, q, **params))

    for q in (key, f"{key} x", f"x {key}"):  # one word; the start of the name; words in any order
        assert await types(q, types="Person") == ["Person"]
        assert await types(q, types="Person,Place") == ["Person", "Place"]
        # "Name" is no record class: nobody can ask for it, and it is not among all.
        assert await types(q) == ["Group", "Person", "Place"]


async def test_unpublished_entities_are_not_found(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    draft = EntityLabelStatus.DRAFT
    await put_label(db_engine, uri_of(key, "draft"), "Person", f"{key} Draft", status=draft)
    assert await ask(client, headers, key) == []


# --- the answer ---------------------------------------------------------------------------------


async def test_response_shape_unchanged(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    person_uri, place, country = (uri_of(key, name) for name in ("person", "place", "country"))
    concept = f"{AAT}{key}"
    await put_label(
        db_engine,
        person_uri,
        "Person",
        f"{key} Rembrandt",
        labels={"en": f"{key} Rembrandt", "fr": f"{key} Rembrandt (fr)"},
        born="1606",
        died="1669",
    )
    await put_label(db_engine, place, "Place", f"{key} Leiden", parents={country: "Nederland"})
    names = {"en": "Netherlands", "fr": "Pays-Bas"}
    await put_label(db_engine, country, "Place", "Netherlands", labels=names)
    await put_label(db_engine, concept, "Type", f"{key} oil paintings", source="aat")
    response = await client.get(
        PATH,
        params={"q": key, "types": "Person,Place,Type"},
        headers={**headers, "Accept-Language": "fr-CH, fr;q=0.9"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == [
        {
            "id": place,
            "type": "Place",
            "label": f"{key} Leiden",
            "context": "Pays-Bas",
            "source": "local",
            "record_id": None,
        },
        {
            "id": person_uri,
            "type": "Person",
            "label": f"{key} Rembrandt (fr)",
            "context": "1606–1669",
            "source": "local",
            "record_id": None,
        },
        {
            "id": concept,
            "type": "Type",
            "label": f"{key} oil paintings",
            "context": None,
            "source": "aat",
            "record_id": None,
        },
    ]


async def test_the_locale_parameter_comes_before_accept_language(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    labels = {"en": f"{key} Guild", "nl": f"{key} Gilde"}
    await put_label(db_engine, uri_of(key, "g"), "Group", f"{key} Guild", labels=labels)
    hits = await ask(client, {**headers, "Accept-Language": "en"}, key, locale="nl")
    assert [hit["label"] for hit in hits] == [f"{key} Gilde"]


async def test_a_local_record_carries_its_record_id(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    """Step 2.7: the palette opens a hit at ``/edit/{record_id}``; a deleted record has none."""
    key = word()
    live, deleted = new_uri(), new_uri()
    for uri, state in ((live, RecordStatus.ACTIVE), (deleted, RecordStatus.DELETED)):
        await insert_record(
            db_engine, titled_record(uri, f"{key} {state}", "x", PAINTINGS), status=state
        )
        await put_label(db_engine, uri, "HumanMadeObject", f"{key} {state}")
    ids = {hit["id"]: hit["record_id"] for hit in await ask(client, headers, key)}
    assert ids == {live: str(id_of(live)), deleted: None}


async def test_context(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    parent = uri_of(key, "parent")
    hague = {"en": "The Hague", "nl": "Den Haag"}
    await put_label(db_engine, parent, "Place", "The Hague", labels=hague)
    broad = {parent: "stale", "urn:x:unknown": "<a guide term, before T>"}
    rows: list[tuple[str, str, dict[str, Any], str | None]] = [
        ("p1", "Person", {"born": "1606", "died": "1669"}, "1606–1669"),
        ("p2", "Person", {"born": "1901"}, "1901–"),
        ("p3", "Person", {"died": "-43"}, "–-43"),
        ("p4", "Person", {}, None),
        ("place", "Place", {"parents": {parent: "stale"}}, "The Hague"),
        # Several parents: one that has a row comes before one that has only its _label, whatever
        # the alphabet says; the _label is shown when no parent has a row.
        ("type", "Type", {"parents": broad}, "The Hague"),
        ("alone", "Type", {"parents": {"urn:x:unknown": "Unknown parent"}}, "Unknown parent"),
        ("bare", "Material", {"parents": {"urn:x:unknown": None}}, None),
    ]
    for name, type_name, facts, _ in rows:
        await put_label(db_engine, uri_of(key, name), type_name, f"{key} {name}", **facts)
    contexts = {hit["id"]: hit["context"] for hit in await ask(client, headers, key)}
    assert contexts == {uri_of(key, name): context for name, _, _, context in rows}
    dutch = await ask(client, headers, f"{key} place", locale="nl")
    assert [hit["context"] for hit in dutch] == ["Den Haag"]
    # The parent is renamed: shown at once, though the place itself is not written again.
    await put_label(db_engine, parent, "Place", "The Hague (city)")
    renamed = await ask(client, headers, f"{key} place")
    assert [hit["context"] for hit in renamed] == ["The Hague (city)"]


# --- failures -----------------------------------------------------------------------------------


async def test_works_without_qlever(
    db_url: str, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    await put_label(db_engine, uri_of(key, "a"), "Place", f"{key} Amsterdam")
    outgoing = NoNetwork()
    async with serve(db_url, network=outgoing) as client:
        assert await found_uris(client, headers, key) == [uri_of(key, "a")]
    assert outgoing.requests == []


async def test_building_is_503(
    db_url: str,
    db_engine: AsyncEngine,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = word()
    await put_label(db_engine, uri_of(key, "a"), "Place", f"{key} Amsterdam")
    try:
        for state, version in (
            (BUILDING, FOLD_VERSION),
            (None, FOLD_VERSION),
            ("ready", FOLD_VERSION + 1),
        ):
            async with serve(db_url) as client:
                await set_state(db_url, state, fold_version=version)
                response = await client.get(PATH, params={"q": key}, headers=headers)
                assert response.status_code == 503
                assert response.json() == {"code": "LAE-SEARCH-005", "path": PATH, "params": {}}
                assert response.headers["retry-after"] == "30"
                # Seen within STATE_TTL_S, and not asked for before.
                await set_state(db_url)
                again = await client.get(PATH, params={"q": key}, headers=headers)
                assert again.status_code == 503
                with monkeypatch.context() as patch:
                    patch.setattr(autocomplete, "STATE_TTL_S", 0.0)
                    assert await found_uris(client, headers, key) == [uri_of(key, "a")]
    finally:
        await set_state(db_url)
    assert autocomplete.STATE_TTL_S <= 5


async def test_slow_statement_is_503_and_cancelled(
    client: httpx.AsyncClient, db_url: str, headers: dict[str, str]
) -> None:
    """The table is locked, so the statement waits until its limit; it is cancelled there."""
    async with connect(db_url) as blocker:
        async with blocker.transaction():
            await blocker.execute("LOCK TABLE autocomplete_words IN ACCESS EXCLUSIVE MODE")
            started = time.monotonic()
            response = await client.get(PATH, params={"q": word()}, headers=headers)
            assert time.monotonic() - started < 4
            running = await blocker.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND query LIKE '%autocomplete_words%' AND state <> 'idle' "
                "AND pid <> pg_backend_pid()"
            )
    assert response.status_code == 503
    assert response.json() == {"code": "LAE-SEARCH-006", "path": PATH, "params": {}}
    assert response.headers["retry-after"] == "2"
    assert running == 0
    assert await ask(client, headers, word()) == []  # the limits were this transaction's only


async def test_the_limits_do_not_stay_on_the_connection(
    db_url: str,
    db_engine: AsyncEngine,
    network: Network,  # noqa: F811
) -> None:
    """The statement limit and the work memory are the search transaction's. Left on a pooled
    connection, the 2 s would cancel the next long publish that gets it."""
    await set_state(db_url)
    async with serve_app(
        db_url,
        http_transport=network,
        base_uri=BASE_URI,
        internal_token=INTERNAL_TOKEN,
        crdt_ws_url=CRDT_WS_URL,
        db_pool_size=1,
        db_max_overflow=0,
    ) as served:
        editor = await caller(db_engine)
        settings = text(
            "SELECT current_setting('statement_timeout'), current_setting('work_mem'), "
            "current_setting('jit'), pg_backend_pid()"
        )
        async with served.app.state.engine.connect() as conn:
            before = (await conn.execute(settings)).one()
        response = await served.client.get(PATH, params={"q": "limits"}, headers=editor.headers)
        assert response.status_code == 200, response.text
        async with served.app.state.engine.connect() as conn:
            after = (await conn.execute(settings)).one()
    assert after == before  # the same connection (its pid), with the settings it had
    assert before[0] != f"{autocomplete.STATEMENT_TIMEOUT_MS / 1000:g}s"


async def test_gate_is_fair_and_holds_no_connection(
    db_url: str,
    db_engine: AsyncEngine,
    network: Network,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(autocomplete, "AUTOCOMPLETE_SLOTS", 1)
    await set_state(db_url)
    async with serve_app(
        db_url,
        http_transport=network,
        base_uri=BASE_URI,
        internal_token=INTERNAL_TOKEN,
        crdt_ws_url=CRDT_WS_URL,
        db_pool_size=3,
        db_max_overflow=0,
        db_pool_timeout=1.0,
    ) as served:
        editor = await caller(db_engine)
        record_id, _ = await new_draft(served, editor, "Person", person("Gate Gates"))
        slots = autocomplete._process(served.app).slots
        await slots.acquire()  # a request that takes long
        finished: list[int] = []

        async def request(n: int) -> int:
            response = await served.client.get(PATH, params={"q": "gate"}, headers=editor.headers)
            finished.append(n)
            return response.status_code

        waiting = []
        for n in range(30):
            waiting.append(asyncio.create_task(request(n)))
            await asyncio.sleep(0.005)
        assert served.app.state.engine.pool.checkedout() == 0
        published = await publish(served, editor, record_id)
        assert published.status_code == 200, published.text
        assert finished == []
        slots.release()
        assert await asyncio.gather(*waiting) == [200] * 30
        assert finished == list(range(30))


async def test_a_full_gate_is_503(
    db_url: str, headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(autocomplete, "AUTOCOMPLETE_SLOTS", 0)
    monkeypatch.setattr(autocomplete, "GATE_TIMEOUT_S", 0.05)
    async with serve(db_url) as client:
        response = await client.get(PATH, params={"q": "gate"}, headers=headers)
    assert response.status_code == 503
    assert response.json() == {"code": "LAE-SEARCH-006", "path": PATH, "params": {}}
    assert response.headers["retry-after"] == "2"


@pytest.mark.parametrize(
    "q",
    [
        '" } ; DROP ALL ; "',
        "\\u0022 } #",
        "back\\slash",
        "'':* & !'~2' | <->",
        "% _ %%",
        "a'b\"c\\d",
        "~2 rembrandt",
        "\U0001f600 emoji",
        "nul\x00byte",
        "--",
    ],
)
async def test_accidental_syntax(
    client: httpx.AsyncClient, headers: dict[str, str], q: str
) -> None:
    """Whatever is typed is text: never an error."""
    await ask(client, headers, q)


async def test_wildcards_are_not_wild(
    client: httpx.AsyncClient, db_engine: AsyncEngine, headers: dict[str, str]
) -> None:
    key = word()
    await put_label(db_engine, uri_of(key, "x"), "Type", f"{key}xoff")
    assert await ask(client, headers, f"{key}_off") == []
    assert await ask(client, headers, f"{key}%off") == []
    async with db_engine.connect() as conn:  # and the table is still there
        assert await conn.scalar(text("SELECT count(*) > 0 FROM autocomplete_words"))
