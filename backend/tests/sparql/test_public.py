"""The public SPARQL proxy's checks (``lae.sparql.public``; Phase 2 Step 2.17).

``classify`` parses with rdflib's SPARQL 1.1 grammar on a thread with a large stack; only one
SELECT, ASK, CONSTRUCT or DESCRIBE without SERVICE passes.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from lae.sparql import public
from lae.sparql.public import (
    MAX_QUERY_BYTES,
    RateLimiter,
    Refusal,
    classify,
    client_address,
    parse_networks,
)

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"
TRIPLE = "<a:a> <b:b> <c:c>"


async def refused(query: str) -> tuple[int, str]:
    with pytest.raises(Refusal) as caught:
        await classify(query)
    return caught.value.status, caught.value.code


@pytest.mark.parametrize(
    ("query", "form"),
    [
        ("SELECT * WHERE { ?s ?p ?o } LIMIT 1", "SELECT"),
        ("select ?s where { ?s ?p ?o }", "SELECT"),
        ("ASK {}", "ASK"),
        ("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o } LIMIT 1", "CONSTRUCT"),
        ("DESCRIBE <http://example.org/x>", "DESCRIBE"),
        ("BASE <http://e.test/> PREFIX ex: <x#> SELECT ?s WHERE { ?s ex:p <y> }", "SELECT"),
        ("# a comment with INSERT DATA in it\nSELECT * { ?s ?p ?o }", "SELECT"),
        ('SELECT * WHERE { ?s ?p "INSERT DATA { }" }', "SELECT"),
    ],
)
async def test_queries_pass(query: str, form: str) -> None:
    checked = await classify(query)
    assert checked.form == form
    assert checked.text == query


@pytest.mark.parametrize(
    "update",
    [
        f"INSERT DATA {{ {TRIPLE} }}",
        f"insert data {{ {TRIPLE} }}",
        "DELETE WHERE { ?s ?p ?o }",
        "DELETE { ?s ?p ?o } INSERT { ?s ?p 1 } WHERE { ?s ?p ?o }",
        "# SELECT * { ?s ?p ?o }\nCLEAR ALL",
        "DROP GRAPH <http://e.test/g>",
        "LOAD <http://example.org/data.ttl>",
        "CREATE GRAPH <http://e.test/g>",
        "ADD DEFAULT TO <http://e.test/g>",
        f"PREFIX ex: <http://e.test/> INSERT DATA {{ {TRIPLE} }} ; CLEAR ALL",
        # A keyword hidden behind a \\u escape is expanded before the parse.
        f"\\u0049NSERT DATA {{ {TRIPLE} }}",
    ],
)
async def test_updates_are_403(update: str) -> None:
    assert await refused(update) == (403, public.UPDATE_REFUSED)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * WHERE { SERVICE <http://evil.test/sparql> { ?s ?p ?o } }",
        "select * where { service silent <http://evil.test/sparql> { ?s ?p ?o } }",
        "SELECT * WHERE { { OPTIONAL { SERVICE <http://e.test/> { ?s ?p ?o } } } }",
        "ASK { FILTER EXISTS { SERVICE <http://e.test/> { ?s ?p ?o } } }",
        "SELECT * WHERE { ?s ?p ?o MINUS { SERVICE ?endpoint { ?s ?p ?o } } }",
        "CONSTRUCT { ?s ?p ?o } WHERE { SERVICE <http://e.test/> { ?s ?p ?o } }",
    ],
)
async def test_service_is_403(query: str) -> None:
    assert await refused(query) == (403, public.SERVICE_REFUSED)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "# only a comment",
        "PREFIX ex: <http://e.test/>",
        "hello",
        # A query followed by anything else is not one query.
        f"SELECT * WHERE {{ ?s ?p ?o }} INSERT DATA {{ {TRIPLE} }}",
        f"SELECT * WHERE {{ ?s ?p ?o }} ; INSERT DATA {{ {TRIPLE} }}",
        "SELECT * WHERE { ?s ?p ?o } SELECT * WHERE { ?s ?p ?o }",
        # An escape that expands to another escape is refused, not expanded twice.
        'SELECT * WHERE { ?s ?p "\\u005Cu0041" }',
        "SELECT * WHERE { ?s ?p ?o",
    ],
)
async def test_malformed_is_400(query: str) -> None:
    assert await refused(query) == (400, public.MALFORMED_QUERY)


async def test_escapes_are_expanded_once_and_forwarded_expanded() -> None:
    checked = await classify('SELECT * WHERE { ?s ?p "\\u0041" }')
    assert checked.text == 'SELECT * WHERE { ?s ?p "A" }'


async def test_size_limit() -> None:
    query = "SELECT * WHERE { ?s ?p ?o } #" + "x" * MAX_QUERY_BYTES
    assert await refused(query) == (413, public.QUERY_TOO_LARGE)


async def test_a_large_query_parses_on_the_parser_thread() -> None:
    patterns = " ".join(f"?s <http://e.test/p{i}> ?o{i} ." for i in range(1500))
    query = "SELECT * WHERE { " + patterns + " }"
    assert len(query.encode()) < MAX_QUERY_BYTES
    assert (await classify(query)).form == "SELECT"


async def test_deep_nesting_is_400_not_a_crash() -> None:
    depth = 5000
    query = "SELECT * WHERE " + "{ " * depth + "?s ?p ?o " + "} " * depth
    status, code = await refused(query)
    assert (status, code) == (400, public.QUERY_TOO_COMPLEX)
    # The parser thread still answers afterwards.
    assert (await classify("ASK {}")).form == "ASK"


# --- client address -----------------------------------------------------------------------------

PROXY = parse_networks(["10.0.0.0/8", "::1/128"])


@pytest.mark.parametrize(
    ("peer", "forwarded", "trusted", "expected"),
    [
        # No trusted proxies: the header is ignored.
        ("203.0.113.9", ["198.51.100.1"], (), "203.0.113.9"),
        # A peer that is not a trusted proxy: the header is ignored (it could be forged).
        ("203.0.113.9", ["198.51.100.1"], PROXY, "203.0.113.9"),
        # A trusted proxy: the rightmost address that is not a trusted proxy counts.
        ("10.0.0.2", ["198.51.100.1"], PROXY, "198.51.100.1"),
        ("10.0.0.2", ["6.6.6.6, 198.51.100.1, 10.0.0.7"], PROXY, "198.51.100.1"),
        ("10.0.0.2", ["6.6.6.6", "198.51.100.1"], PROXY, "198.51.100.1"),
        # A garbled entry counts the proxy, not a name the client chose.
        ("10.0.0.2", ["6.6.6.6, nonsense"], PROXY, "10.0.0.2"),
        # Only trusted hops: the leftmost one.
        ("10.0.0.2", ["10.0.0.3, 10.0.0.4"], PROXY, "10.0.0.3"),
        ("10.0.0.2", [], PROXY, "10.0.0.2"),
        # An IPv6 client is counted by its /64: every address of it is the same bucket.
        ("::1", ["2001:db8::5"], PROXY, "2001:db8::/64"),
        ("::1", ["2001:db8:0:0:ffff:1:2:3"], PROXY, "2001:db8::/64"),
        ("2001:db8:1:2:3:4:5:6", [], (), "2001:db8:1:2::/64"),
        ("::1", [], (), "::/64"),
        # An IPv4-mapped IPv6 address is the IPv4 address: as a trusted proxy and as a client.
        ("::ffff:10.0.0.2", ["198.51.100.1"], PROXY, "198.51.100.1"),
        ("10.0.0.2", ["::ffff:198.51.100.1"], PROXY, "198.51.100.1"),
        ("::ffff:203.0.113.9", [], (), "203.0.113.9"),
        (None, ["198.51.100.1"], PROXY, "unknown"),
    ],
)
def test_client_address(
    peer: str | None, forwarded: list[str], trusted: tuple[object, ...], expected: str
) -> None:
    assert client_address(peer, forwarded, trusted) == expected  # type: ignore[arg-type]


def test_rate_limiter_is_a_token_bucket_per_address() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert [limiter.take("a", 3) for _ in range(3)] == [0.0, 0.0, 0.0]
    assert limiter.take("a", 3) == 20  # one token per 20 s at 3 a minute
    assert limiter.take("b", 3) == 0.0  # another address has its own bucket
    now[0] += 20.0
    assert limiter.take("a", 3) == 0.0
    assert limiter.take("a", 3) > 0


def test_charge_takes_more_tokens_and_is_bounded() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert limiter.take("a", 60) == 0.0  # 59 left
    limiter.charge("a", 60, 0.0)  # nothing to charge
    limiter.charge("a", 60, 58.5)  # 0.5 left: not enough for a request
    assert limiter.take("a", 60) == 1
    assert limiter.take("b", 60) == 0.0  # another address is not charged
    # However slow the parse was, the bucket goes to -rate at most: two minutes of waiting.
    limiter.charge("a", 60, 10_000.0)
    assert limiter.take("a", 60) == 61
    now[0] += 61.0
    assert limiter.take("a", 60) == 0.0
    # An address the limiter has not seen starts from a full bucket.
    limiter.charge("c", 60, 59.5)
    assert limiter.take("c", 60) > 0


def test_parse_cost() -> None:
    assert public.parse_cost(0.0) == 0.0
    assert public.parse_cost(public.PARSE_FREE_SECONDS) == 0.0
    assert public.parse_cost(public.PARSE_FREE_SECONDS + 7.0) == pytest.approx(70.0)


async def test_the_parser_reports_the_time_of_a_parse_its_caller_gave_up_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A thread cannot be stopped: the parse runs to its end after the caller's timeout, and its
    # real duration is reported (the proxy charges it to the caller's bucket).
    release = threading.Event()

    def slow(raw: str) -> public.CheckedQuery:
        release.wait(10)
        return public.CheckedQuery(raw, "ASK")

    monkeypatch.setattr(public, "classify_sync", slow)
    monkeypatch.setattr(public, "PARSE_TIMEOUT_SECONDS", 0.2)
    took: list[float] = []
    reported = asyncio.Event()

    def report(seconds: float) -> None:
        took.append(seconds)
        reported.set()

    with pytest.raises(Refusal) as caught:
        await classify("ASK {}", report)
    assert (caught.value.status, caught.value.code) == (400, public.QUERY_TOO_COMPLEX)
    assert took == []  # still running
    await asyncio.sleep(0.2)
    release.set()
    await asyncio.wait_for(reported.wait(), 5)
    assert len(took) == 1
    assert took[0] >= 0.35
    monkeypatch.undo()
    assert (await classify("ASK {}")).form == "ASK"  # the thread serves the next request


SERVICE = "SERVICE <http://internal.test/> { ?a ?b ?c }"


@pytest.mark.parametrize(
    "query",
    [
        # SPARQL (and QLever) end a comment at CR or LF, rdflib at LF only: to rdflib these
        # were one comment, to QLever a SERVICE that it ran (seen against QLever 0.5).
        f"SELECT * WHERE {{ ?s ?p ?o #c\r {SERVICE}\n }}",
        f"SELECT * WHERE {{ ?s ?p ?o . #\r{SERVICE}\n}}",
        f"#\r SELECT * WHERE {{ ?s ?p ?o #\r {SERVICE} \r\n }}",
        # The same with the CR written as an escape (expanded before the parse).
        f"SELECT * WHERE {{ ?s ?p ?o #c\\u000D {SERVICE}\n }}",
        f"SELECT * WHERE {{ ?s ?p ?o #c\\U0000000D {SERVICE}\n }}",
    ],
)
async def test_a_carriage_return_ends_a_comment(query: str) -> None:
    assert await refused(query) == (403, public.SERVICE_REFUSED)


async def test_a_lone_carriage_return_is_forwarded_as_a_line_feed() -> None:
    checked = await classify("SELECT * WHERE { ?s ?p ?o #c\r } #\r\n")
    assert checked.text == "SELECT * WHERE { ?s ?p ?o #c\n } #\r\n"
    assert (await classify("SELECT *\rWHERE {\r ?s ?p ?o\r}")).text.count("\r") == 0


@pytest.mark.parametrize(
    "query",
    [
        # Nothing shaped like SERVICE reaches QLever, even where rdflib sees a comment or a
        # string: the second check does not depend on both parsers cutting the same tokens.
        f"SELECT * WHERE {{ ?s ?p ?o # {SERVICE}\n }}",
        f"SELECT * WHERE {{ ?s ?p ?o }} # {SERVICE}",
        f'SELECT * WHERE {{ ?s ?p "x {SERVICE}" }}',
        f"SELECT * WHERE {{ ?s ?p '''x\n{SERVICE}''' }}",
        "SELECT * WHERE { ?s ?p ?o # service silent ?x {\n }",
        "SELECT * WHERE { ?s ?p ?o # x.SERVICE<http://internal.test/>{\n }",
    ],
)
async def test_text_shaped_like_service_is_403_wherever_it_is(query: str) -> None:
    assert await refused(query) == (403, public.SERVICE_REFUSED)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * WHERE { ?service ?p ?o OPTIONAL { ?service ?q ?r } }",
        "SELECT * WHERE { ?s ?p ?service { ?a ?b ?c } }",
        "PREFIX ex: <http://e.test/> SELECT * WHERE { ?s ex:service ?o { ?a ?b ?c } }",
        "PREFIX ex: <http://e.test/> SELECT * WHERE { ?s ex:tea-service ?o { ?a ?b ?c } }",
        "SELECT * WHERE { ?s ?p <http://e.test/service> { ?a ?b ?c } }",
        'SELECT * WHERE { ?s ?p "tea service" . OPTIONAL { ?s ?q ?r } }',
        'SELECT * WHERE { ?s ?p "service" { ?a ?b ?c } }',
        "# asks the public SPARQL service\nSELECT * WHERE { ?s ?p ?o }",
        'SELECT * WHERE { ?s ?p ?o FILTER(CONTAINS(?o, "Customer Service: desk")) { ?a ?b ?c } }',
    ],
)
async def test_the_word_service_alone_is_not_refused(query: str) -> None:
    assert (await classify(query)).form == "SELECT"


def test_the_service_shape_allows_comments_between_its_tokens() -> None:
    for text in (
        "SERVICE#c\n# d\n ex:endpoint #e\n {",
        "service\tSILENT#c\r<http://internal.test/>{",
        "} . SERVICE $endpoint\n{",
    ):
        assert public._SERVICE_SHAPE.search(text) is not None, text


def test_the_service_shape_is_checked_in_bounded_time() -> None:
    # Possessive quantifiers: no backtracking over a long comment or a long run of comments.
    for text in ("SERVICE #" + "a" * 64_000, "SERVICE\n" + "# SERVICE\n" * 6_000):
        started = time.perf_counter()
        assert public._SERVICE_SHAPE.search(text) is None
        assert time.perf_counter() - started < 5.0


async def test_an_escaped_lone_surrogate_is_400() -> None:
    # It is no character: it cannot be sent to QLever (it was an unhandled UnicodeEncodeError).
    assert await refused("SELECT * WHERE { ?s ?p '\\uD800' }") == (400, public.MALFORMED_QUERY)
    assert (await classify("SELECT * WHERE { ?s ?p '\\U0001F600' }")).form == "SELECT"


def test_rate_limiter_forgets_the_oldest_addresses() -> None:
    limiter = RateLimiter()
    limiter.MAX_ADDRESSES = 10  # type: ignore[misc]
    for number in range(50):
        limiter.take(f"10.0.0.{number}", 60)
    assert len(limiter._buckets) == 10


def test_every_sparql_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text(encoding="utf-8"))
    assert {key for key in messages if key.startswith("LAE-SPARQL-")} == set(public.CODES)
