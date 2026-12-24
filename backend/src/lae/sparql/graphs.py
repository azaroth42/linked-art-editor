"""The graphs of the index that code outside this package names."""

from __future__ import annotations

from typing import Final

DEFAULT_GRAPH: Final = "http://qlever.cs.uni-freiburg.de/builtin-functions/default-graph"
"""QLever's name for the graph of triples loaded or inserted without one, where every published
record lives. A pattern without ``GRAPH`` reads the union of all graphs, not this one."""
