"""What the write side assumes about QLever's graphs and its order of IRIs (contract 2.20d §2.3,
§2.11, §3.4; review of PR #328), beside ``test_union_and_default_graph``.

Marked ``integration``; run locally only, never in CI.
"""

from __future__ import annotations

import httpx
import pytest

from lae.api.sparql_public import public_graphs
from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS, in_search_graph
from lae.sparql import DEFAULT_GRAPH
from lae.sync.audit import index_query
from lae.sync.events import IndexUpdate, render
from tests.sync.test_qlever_integration import Server, Start, start_qlever  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

BASE = "https://data.test/id/"
A = BASE + "01900000-0000-7000-8000-00000000000a"
B = BASE + "01900000-0000-7000-8000-00000000000b"
P = "https://x.test/p"
SIDECAR = "urn:graph:sidecar:aat"
LOADED = "urn:graph:sidecar:tgn:2026"


def quad(line: str, graph: str) -> str:
    return f"{line[:-1]}<{graph}> ."


async def rows(server: Server, query: str, graphs: list[str] | None = None) -> list[list[str]]:
    """The answer to ``query`` as ``/sparql`` sends it: with the graphs the public may read."""
    form: dict[str, str | list[str]] = {"query": query}
    if graphs is not None:
        form |= {"default-graph-uri": graphs, "named-graph-uri": graphs}
    async with httpx.AsyncClient() as http:
        response = await http.post(
            server.url, data=form, headers={"Accept": "text/tab-separated-values"}
        )
    response.raise_for_status()
    return sorted(line.split("\t") for line in response.text.splitlines()[1:] if line)


async def test_each_operation_touches_only_its_graph(start_qlever: Start) -> None:  # noqa: F811
    """The same triple in the default graph, the search graph and a sidecar graph: the first
    operation takes it from the default graph alone, the second from the search graph alone, and
    ``DELETE DATA`` without a graph from the default graph alone."""
    same = f'<{A}> <{P}> "same" .'
    other = f'<{B}> <{P}> "same" .'
    server = await start_qlever(
        [same, other],
        quads=[quad(line, graph) for line in (same, other) for graph in (SEARCH_GRAPH, SIDECAR)],
    )

    async def held(uri: str) -> list[str]:
        found = await rows(server, f"SELECT ?g WHERE {{ GRAPH ?g {{ <{uri}> ?p ?o }} }}")
        named = sorted(row[0] for row in found)
        if await server.count(f"GRAPH <{DEFAULT_GRAPH}> {{ <{uri}> ?p ?o }}"):
            named.append("default")
        return [name.strip("<>") for name in named]

    everywhere = sorted([SEARCH_GRAPH, SIDECAR]) + ["default"]
    assert await held(A) == await held(B) == everywhere
    async with server.client() as client:
        await client.update(render(IndexUpdate(retract=frozenset({A}))))
        assert await held(A) == sorted([SEARCH_GRAPH, SIDECAR])
        await client.update(render(IndexUpdate(retract_search=frozenset({A}))))
        assert await held(A) == [SIDECAR]
        await client.update(render(IndexUpdate(delete=frozenset({other}))))
        assert await held(B) == sorted([SEARCH_GRAPH, SIDECAR])
        await client.update(render(IndexUpdate(delete_search=frozenset({other}))))
        assert await held(B) == [SIDECAR]
        # Both again, in one update of four operations, and both gone again.
        both = IndexUpdate(insert=frozenset({same}), insert_search=frozenset({same}))
        await client.update(render(both))
        assert await held(A) == everywhere
        gone = IndexUpdate(retract=frozenset({A}), retract_search=frozenset({A}))
        await client.update(render(gone))
        assert await held(A) == [SIDECAR]


async def test_the_public_graphs_hide_the_search_graph(start_qlever: Start) -> None:  # noqa: F811
    """With the parameters ``/sparql`` sends, no form of query reads ``urn:graph:search``, and
    the sidecar graphs answer. The parameters win over a ``FROM`` in the text, which is why the
    proxy sends none for such a query."""
    word = f'<{A}> <{SEARCH_NS}word> "night" .'
    server = await start_qlever(
        [f'<{A}> <{P}> "own" .', f"<{A}> <{P}> <{B}> ."],
        quads=[
            in_search_graph(word),
            in_search_graph(f"<{A}> <{SEARCH_NS}record> <https://x.test/Class> ."),
            quad(f'<https://x.test/term> <{P}> "label" .', SIDECAR),
            quad(f'<https://x.test/place> <{P}> "place" .', LOADED),
        ],
    )
    graphs = public_graphs([LOADED])
    assert SEARCH_GRAPH not in graphs
    ix = f"<{SEARCH_NS}word>"
    hidden = [
        f"SELECT ?s WHERE {{ ?s {ix} ?w }}",
        f"SELECT ?s WHERE {{ GRAPH <{SEARCH_GRAPH}> {{ ?s ?p ?o }} }}",
        f"SELECT ?s WHERE {{ GRAPH ?g {{ ?s {ix} ?w }} }}",
        f"SELECT ?s WHERE {{ ?s <{P}> ?o FILTER EXISTS {{ ?s {ix} ?w }} }}",
        f"SELECT ?s WHERE {{ {{ SELECT ?s WHERE {{ ?s {ix} ?w }} }} }}",
        f"SELECT ?o WHERE {{ <{A}> ({ix}|<{SEARCH_NS}record>)+ ?o }}",
        f"SELECT ?s WHERE {{ ?s <{P}> ?o OPTIONAL {{ GRAPH ?g {{ ?s {ix} ?w }} }} "
        "FILTER(BOUND(?w)) }",
        f"SELECT ?s FROM <{SEARCH_GRAPH}> WHERE {{ ?s {ix} ?w }}",
        f"SELECT ?s FROM NAMED <{SEARCH_GRAPH}> WHERE {{ GRAPH ?g {{ ?s {ix} ?w }} }}",
    ]
    for query in hidden:
        assert await rows(server, query, graphs) == [], query
    assert await rows(server, hidden[0]) == [[f"<{A}>"]]  # without the parameters it is there
    assert await rows(server, hidden[-2]) == [[f"<{A}>"]]  # and a FROM of its own reads it
    everything = await rows(server, f"SELECT ?p ?o WHERE {{ <{A}> ?p ?o }}", graphs)
    assert everything == [[f"<{P}>", '"own"'], [f"<{P}>", f"<{B}>"]]
    found = await rows(server, "SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }", graphs)
    assert [row[0].strip("<>") for row in found] == sorted([DEFAULT_GRAPH, LOADED, SIDECAR])
    for graph, label in ((SIDECAR, "label"), (LOADED, "place")):
        asked = f"SELECT ?o WHERE {{ GRAPH <{graph}> {{ ?s <{P}> ?o }} }}"
        assert await rows(server, asked, graphs) == [[f'"{label}"']]
    assert len(await rows(server, f"SELECT ?s WHERE {{ ?s <{P}> ?o }}", graphs)) == 4


async def test_the_audit_finds_the_nodes_of_its_record_only(start_qlever: Start) -> None:  # noqa: F811
    """``index_query`` asks for a range of IRIs. QLever orders IRIs by collation, not by code
    point: the range is the record's nodes only because a record's URI and its node ids are
    lower-case UUIDs (``lae.ids``). The last assertion shows what the range would take in
    otherwise: the same URI in another case. Nodes added by an update are found like built ones.
    """
    nodes = [f"{A}/node/01900000-0000-7000-8000-0000000000{k:02x}" for k in (0, 0x9F, 0xFF)]
    built = [f'<{s}> <{P}> "x" .' for s in (A, *nodes[:2], B, f"{B}/node/{nodes[0][-36:]}")]
    server = await start_qlever(built)
    added = f'<{nodes[2]}> <{P}> "x" .'
    upper = f'<{BASE}{A[len(BASE) :].upper()}/node/{nodes[0][-36:]}> <{P}> "x" .'
    async with server.client() as client:
        await client.update(render(IndexUpdate(insert=frozenset({added}))))
        found = {str(row["s"]) for row in await client.query_cells(index_query(A))}
        assert found == {f"<{s}>" for s in (A, *nodes)}
        await client.update(render(IndexUpdate(insert=frozenset({upper}))))
        found = {str(row["s"]) for row in await client.query_cells(index_query(A))}
        assert found == {f"<{s}>" for s in (A, *nodes)} | {upper.split(" ")[0]}
