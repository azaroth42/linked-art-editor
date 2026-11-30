"""lae's additions to the vendored builder, and the known limits in lae/sparql/README.md.

``test_service_with_full_iri_is_not_given_a_colon`` is vendored from
lux/qlever-middletier/tests/test_terms_escaping.py @ 7b38ac1ef449ad8c2ca6c5cefdf03ce6c7921e96
(the SERVICE rendering test that Step 1.3 left for this step).
"""

from __future__ import annotations

import pyoxigraph as ox
import pytest

from lae.sparql import (
    DeleteData,
    GraphPattern,
    InsertData,
    OrderBy,
    SelectQuery,
    Triple,
    Values,
    iri,
    string_literal,
)
from lae.sparql.updates import build_update

from .sparql_testing import algebra, parser

S = "https://example.org/id/1"
A = f'<{S}> <https://example.org/p> "one" .'
B = f"<{S}> <https://example.org/p> <https://example.org/b> ."


def test_service_with_full_iri_is_not_given_a_colon() -> None:
    svc = GraphPattern(service="<http://127.0.0.1:8081/sparql>")
    svc.add_triples([Triple("?uri", "<http://ex/similarTo>", '"x"')])
    where = GraphPattern()
    where.add_nested_graph_pattern(svc)
    q = SelectQuery()
    q.add_variables(["?uri"])
    q.set_where_pattern(where)
    text = q.get_text()
    assert "SERVICE <http://127.0.0.1:8081/sparql> {" in text
    algebra(text)  # parses


def test_insert_and_delete_data_delegate_to_the_update_builders() -> None:
    assert InsertData([B, A, A]).get_text() == build_update((), [A, B])
    assert DeleteData([B, A]).get_text() == build_update([A, B], ())
    assert InsertData([A]).get_text().startswith("INSERT DATA {\n")
    assert DeleteData([A]).get_text().startswith("DELETE DATA {\n")


def test_empty_data_blocks_render_nothing() -> None:
    assert InsertData([]).get_text() == ""
    assert DeleteData([]).get_text() == ""


@pytest.mark.parametrize(
    "line",
    [
        "?s <https://example.org/p> <https://example.org/o> .",  # a variable
        f"<{S}> <https://example.org/p> <https://example.org/o>",  # no full stop
        f'<{S}> <https://example.org/p> "x" . }} ; DROP ALL ; INSERT DATA {{ <a> <b> "c" .',
        f"<{S}> <https://example.org/p> <https://example.org/o> .\nDROP ALL",
    ],
)
def test_data_blocks_refuse_lines_that_are_not_canonical(line: str) -> None:
    with pytest.raises(ValueError):
        InsertData([line])
    with pytest.raises(ValueError):
        DeleteData([line])


def test_data_blocks_apply_in_a_store() -> None:
    store = ox.Store()
    store.update(InsertData([A, B]).get_text())
    assert len(store) == 2
    store.update(DeleteData([A]).get_text())
    assert [quad.object for quad in store] == [ox.NamedNode("https://example.org/b")]
    parser.parseUpdate(InsertData([A]).get_text())


# --- known limits (lae/sparql/README.md): these pin today's behaviour --------------------------


def test_limit_order_by_with_several_variables_is_not_sparql() -> None:
    """One ``OrderBy`` per variable is the supported form."""
    assert OrderBy(["?a", "?b"]).get_text() == "ASC(?a ?b)"
    query = SelectQuery().add_variables(["?a", "?b"])
    query.set_where_pattern(GraphPattern().add_triples(Triple("?a", "<http://ex/p>", "?b")))
    query.add_order_by(OrderBy(["?a"])).add_order_by(OrderBy(["?b"], descending=True))
    assert "ORDER BY ASC(?a) DESC(?b)" in query.get_text()
    algebra(query.get_text())


def test_limit_values_brackets_any_string_starting_with_http() -> None:
    """A bare value starting with ``http`` is bracketed unchecked; pass iri() or
    string_literal() output instead."""
    assert Values(["http://x/a b"], "?v").get_text() == "VALUES ?v {<http://x/a b>}"
    assert Values(["httpfoo"], "?v").get_text() == "VALUES ?v {<httpfoo>}"
    safe = Values([iri("http://x/a"), string_literal("http text")], "?v").get_text()
    assert safe == 'VALUES ?v {<http://x/a> "http text"}'
