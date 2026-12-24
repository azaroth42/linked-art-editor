"""SPARQL text, built by code (lae/sparql/README.md).

- ``terms``: the leaves (triples, filters, bindings, ...) and the two functions that make user
  values safe, ``iri`` and ``string_literal`` (vendored from LUX's qleverlux).
- ``builder``: graph patterns, SELECT and DELETE/INSERT/WHERE queries (vendored from qleverlux),
  plus ``InsertData`` and ``DeleteData``.
- ``updates``: the sync worker's ``DELETE`` / ``DELETE DATA`` / ``INSERT DATA`` strings.

``DEFAULT_GRAPH`` is QLever's name for the graph of triples loaded or inserted without one, where
every published record lives. A pattern without ``GRAPH`` reads the union of all graphs.
"""

from lae.sparql.builder import (
    BNode,
    DeleteData,
    GraphPattern,
    InsertData,
    SelectQuery,
    SPARQLGraphPattern,
    SPARQLQuery,
    SPARQLSelectQuery,
    SPARQLUpdateQuery,
    UpdateQuery,
)
from lae.sparql.graphs import DEFAULT_GRAPH
from lae.sparql.terms import (
    AbstractTerm,
    Binding,
    Bound,
    Filter,
    GroupBy,
    Having,
    IfClause,
    OrderBy,
    Prefix,
    Triple,
    Values,
    Variable,
    in_brackets,
    indent,
    iri,
    string_literal,
)

__all__ = [
    "DEFAULT_GRAPH",
    "AbstractTerm",
    "BNode",
    "Binding",
    "Bound",
    "DeleteData",
    "Filter",
    "GraphPattern",
    "GroupBy",
    "Having",
    "IfClause",
    "InsertData",
    "OrderBy",
    "Prefix",
    "SPARQLGraphPattern",
    "SPARQLQuery",
    "SPARQLSelectQuery",
    "SPARQLUpdateQuery",
    "SelectQuery",
    "Triple",
    "UpdateQuery",
    "Values",
    "Variable",
    "in_brackets",
    "indent",
    "iri",
    "string_literal",
]
