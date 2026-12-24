"""Updates for the tests that run on ``pyoxigraph``."""

from __future__ import annotations

from collections.abc import Iterable

from lae.sparql import DEFAULT_GRAPH
from lae.sparql.updates import render_update


def retraction(subjects: Iterable[str]) -> str:
    """The operation that removes every triple of ``subjects`` in the default graph, whose QLever
    name ``pyoxigraph`` does not know."""
    update = render_update(
        retract=subjects,
        retract_search=(),
        delete=(),
        insert=(),
        delete_search=(),
        insert_search=(),
    )
    return update.replace(f"GRAPH <{DEFAULT_GRAPH}> ", "")
