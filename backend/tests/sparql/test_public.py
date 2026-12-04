"""The public SPARQL proxy's checks (``lae.sparql.public``; Phase 2 Step 2.17).

``classify`` parses with rdflib's SPARQL 1.1 grammar on a thread with a large stack; only one
SELECT, ASK, CONSTRUCT or DESCRIBE without SERVICE passes.
"""

from __future__ import annotations

import json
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
        ("::1", ["2001:db8::5"], PROXY, "2001:db8::5"),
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


def test_rate_limiter_forgets_the_oldest_addresses() -> None:
    limiter = RateLimiter()
    limiter.MAX_ADDRESSES = 10  # type: ignore[misc]
    for number in range(50):
        limiter.take(f"10.0.0.{number}", 60)
    assert len(limiter._buckets) == 10


def test_every_sparql_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text(encoding="utf-8"))
    assert {key for key in messages if key.startswith("LAE-SPARQL-")} == set(public.CODES)
