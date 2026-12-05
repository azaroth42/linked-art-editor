"""The form in which canonical lines go to the SPARQL index: large integers as decimals (ADR-0069).

QLever 0.6.0 stores an integer in 60 bits, ``-2**59 … 2**59 - 1`` (``QLEVER_INT_MIN`` …
``QLEVER_INT_MAX``). An integer literal outside that range (``xsd:integer``, or one of the
integer types derived from it) does not reach the index as written:

- beyond 64 bits (``2**64 - 1``, which a record may hold: ``lae.projection.rules.INT_MAX``), the
  parser refuses it: ``qlever index`` fails the whole build and a SPARQL update that contains
  it is answered 400 (issue #293);
- within 64 bits, it is stored wrapped, without a word: ``2**59`` is read back as ``-2**59``,
  ``2**63 - 1`` as ``-1``.

QLever's ``parser-integer-overflow-behavior`` setting does not help. 0.6.0 does not pass it on
to the parsers that read the input (fixed upstream after 0.6.0, QLever PR 3401), updates never
read it, and where it works it covers only the values beyond 64 bits, not the wrapped ones.

So every line that goes to the index passes through ``index_line`` first: the export that
builds load (``lae.bootstrap.export``), every update (``lae.sparql.updates``) and the graph files
of sidecar datasets (``lae.sidecar.build``). It writes such a literal as an ``xsd:decimal`` with
the same digits. QLever stores every decimal as a double, so the index holds the nearest double
(``2**64`` for ``2**64 - 1``) and answers it as an ``xsd:double``: a SPARQL query sees a
number close to the value, never a wrong one, and nothing fails. Every other line is returned
unchanged, so for all data that QLever can hold the index form is the canonical line.

The canonical lines themselves (revisions, diffs, ``EXPANDER_VERSION``) do not change: this is
the index's spelling only. Both sides of an update are rewritten the same way, so a ``DELETE
DATA`` still names the triple its ``INSERT DATA`` wrote. ``index_value`` is the value the index
holds for an integer, which the consistency audit compares with (``lae.sync.audit``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from lae.rdf.canonical import XSD

QLEVER_INT_MIN: Final = -(2**59)
QLEVER_INT_MAX: Final = 2**59 - 1
"""The integers QLever 0.6.0 stores exactly (60 bits, two's complement)."""

XSD_DECIMAL: Final = XSD + "decimal"

INTEGER_TYPES: Final = frozenset(
    XSD + name
    for name in (
        "integer",
        "int",
        "long",
        "short",
        "byte",
        "nonNegativeInteger",
        "nonPositiveInteger",
        "negativeInteger",
        "positiveInteger",
        "unsignedLong",
        "unsignedInt",
        "unsignedShort",
        "unsignedByte",
    )
)
"""The datatypes QLever reads as integers (and ``xsd:unsignedByte``, which it would if it did)."""

_INTEGER: Final = re.compile(r"([+-]?)0*([0-9]+)")
_MAX_DIGITS: Final = len(str(2**59))
"""More digits than this (leading zeros dropped) is always outside the range."""


def fits_index(value: int) -> bool:
    """True if QLever stores the integer ``value`` exactly."""
    return QLEVER_INT_MIN <= value <= QLEVER_INT_MAX


def index_value(value: int) -> int | float:
    """The value the index holds for the integer ``value``: itself, or the nearest double."""
    return value if fits_index(value) else float(value)


def index_line(line: str) -> str:
    """``line`` (canonical N-Triples) as the index is given it (module docstring).

    An integer literal object that QLever cannot hold becomes ``"<digits>"^^xsd:decimal`` (sign
    kept, a ``+`` and leading zeros dropped); every other line is returned unchanged.
    """
    if not line.endswith("> ."):
        return line
    end = line.rfind('"^^<')
    if end < 0 or line[end + 4 : -3] not in INTEGER_TYPES:
        return line
    start = line.rfind('"', 0, end)
    match = _INTEGER.fullmatch(line, start + 1, end)
    if match is None:
        return line
    sign = "-" if match[1] == "-" else ""
    digits = match[2]
    if len(digits) <= _MAX_DIGITS and fits_index(int(sign + digits)):
        return line
    return f'{line[:start]}"{sign}{digits}"^^<{XSD_DECIMAL}> .'


def index_lines(lines: Iterable[str]) -> list[str]:
    """``index_line`` of each line, in order."""
    return [index_line(line) for line in lines]
