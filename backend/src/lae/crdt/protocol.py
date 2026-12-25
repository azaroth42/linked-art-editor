"""Byte-level helpers for the y-sync and awareness protocols that ``pycrdt`` does not expose.

These live here, all pure functions:

- the awareness update codec (``decode_awareness`` / ``encode_awareness``), which the room needs
  to stamp the authenticated identity on every presence state and to remove the states of a
  closed socket (S2 findings 4 and 5);
- ``check_update``, which rejects bytes that are not a Yjs update *before* they are persisted
  (a row that cannot be decoded would otherwise fail every later rehydration), and updates whose
  clocks yrs cannot hold (``check_ranges``, issue #345: contract 1.8b §3 item 14);
- ``is_integrated``, which tells whether a document has integrated the whole of an update. An
  update that arrives before something it depends on is kept by yrs as *pending* (or, for a
  struct whose own client's earlier clocks are missing, integrated out of order), and
  ``Doc.get_update()`` leaves pending structs and pending deletes out (measured on the pinned
  pycrdt 0.14.13). ``is_integrated`` is the completeness check of ``lae.crdt.rooms`` invariant
  9: a room accepts an update only if its shadow integrated all of it. Its answer holds only for
  updates that ``check_ranges`` passes: yrs misreads higher clocks. It compares clocks, not
  where yrs put the items, so it cannot tell whether a ``Doc`` rebuilt from ``get_update()``
  would resolve crafted bytes the same way; that is why a room's document is never rebuilt from
  ``get_update()`` but replayed from its lineage (``lae.crdt.rooms`` invariant 10), and a
  compaction is verified before it is written (invariant 4).

Formats (Yjs update v1, lib0 encoding): a var-uint is 7 bits per byte, least significant group
first, high bit set on every byte but the last. A state vector is ``n, (client, clock) * n``.
An update is ``<struct blocks>, <delete set>``; when it has no struct block it starts with the
byte ``0`` and the delete set follows: ``n, (client, m, (clock, length) * m) * n``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Final

import pycrdt

EMPTY_UPDATE: Final = b"\x00\x00"
"""The update that changes nothing (no struct block, empty delete set)."""

AwarenessEntry = tuple[int, int, dict[str, Any] | None]
"""``(client id, clock, state)``; ``state`` is ``None`` when the client is leaving."""


class ProtocolError(ValueError):
    """A message, update or awareness payload that cannot be decoded."""


class YrsPanicError(RuntimeError):
    """yrs panicked (a Rust ``panic!``); the document it happened in cannot be relied on."""


@contextmanager
def panics_raised() -> Iterator[None]:
    """Turn a Rust panic in the block into :class:`YrsPanicError`, an ordinary ``Exception``.

    pyo3 raises ``PanicException``, which derives from ``BaseException`` and so passes every
    ``except Exception`` that should contain it. Cancellation and exits are left alone.
    """
    try:
        yield
    except (Exception, asyncio.CancelledError, GeneratorExit, KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        raise YrsPanicError(repr(exc)) from exc


class _Reader:
    """Sequential var-uint / var-string reader over one payload."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def var_uint(self) -> int:
        value = 0
        shift = 0
        while True:
            if self.pos >= len(self.data) or shift > 63:
                raise ProtocolError("truncated or oversized var-uint")
            byte = self.data[self.pos]
            self.pos += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    def var_string(self) -> str:
        length = self.var_uint()
        end = self.pos + length
        if end > len(self.data):
            raise ProtocolError("truncated string")
        try:
            text = self.data[self.pos : end].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError("string is not UTF-8") from exc
        self.pos = end
        return text

    @property
    def done(self) -> bool:
        return self.pos >= len(self.data)


def _var_uint(value: int) -> bytes:
    return pycrdt.write_var_uint(value)


def frame_payload(frame: bytes) -> bytes:
    """Return the single length-prefixed payload of a frame body (the part after the type bytes)."""
    reader = _Reader(frame)
    length = reader.var_uint()
    end = reader.pos + length
    if end > len(frame):
        raise ProtocolError("truncated message")
    return frame[reader.pos : end]


def decode_awareness(payload: bytes) -> list[AwarenessEntry]:
    """Decode an awareness update into ``(client id, clock, state)`` entries.

    A state that is not a JSON object (``null`` included) is returned as ``None``: the protocol
    only defines objects and ``null``, and ``null`` removes the client.
    """
    reader = _Reader(payload)
    entries: list[AwarenessEntry] = []
    for _ in range(reader.var_uint()):
        client_id = reader.var_uint()
        clock = reader.var_uint()
        raw = reader.var_string()
        try:
            state = json.loads(raw) if raw else None
        except ValueError as exc:
            raise ProtocolError("awareness state is not JSON") from exc
        entries.append((client_id, clock, state if isinstance(state, dict) else None))
    return entries


def encode_awareness(entries: list[AwarenessEntry]) -> bytes:
    """Encode ``(client id, clock, state)`` entries as an awareness update."""
    parts = [_var_uint(len(entries))]
    for client_id, clock, state in entries:
        text = json.dumps(state, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        parts += [_var_uint(client_id), _var_uint(clock), _var_uint(len(text)), text]
    return b"".join(parts)


MESSAGE_SYSTEM: Final = 100
"""Message type of a server-to-client notice on a room socket (Step 2.17).

y-websocket dispatches a binary frame on its first var-uint (0 sync, 1 awareness, 2 auth, 3
query-awareness) through ``provider.messageHandlers``; the editor registers a handler for this
type. The frame is ``var-uint 100, var-string <JSON object>``, e.g. ``{"type": "maintenance"}``.
"""


def encode_system_message(message: dict[str, Any]) -> bytes:
    """A ``MESSAGE_SYSTEM`` frame carrying ``message`` as JSON."""
    text = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _var_uint(MESSAGE_SYSTEM) + _var_uint(len(text)) + text


def decode_state_vector(state: bytes) -> dict[int, int]:
    """Decode a state vector to ``{client id: clock}`` (the next clock expected per client)."""
    reader = _Reader(state)
    return {reader.var_uint(): reader.var_uint() for _ in range(reader.var_uint())}


MAX_CLOCK: Final = 2**31 - 1
"""The highest clock, and the highest *end* (clock + length), an update may name.

yrs keeps clocks in 32 unsigned bits but compares two of them as the signed difference
``local as i32 - remote as i32`` (``Update::integrate``), so it is right only while both are at most
2^31 - 1. An end counts because it becomes a state vector entry, i.e. the next ``local``.
"""

MAX_CLIENT_ID: Final = 2**53 - 1
"""The highest client id: Yjs refuses to read more (``Number.MAX_SAFE_INTEGER``), and yrs keeps
only the lower 53 bits, so a higher one would pose as another client."""

MAX_VALUE_DEPTH: Final = 128
"""Deepest nesting of one lib0 "any" value (a plain value stored in a map or list).

yrs decodes nested values recursively without a limit: some 30,000 levels (60 KB) overflow the
stack and kill the process. 128 is what its JSON decoder allows; the projection refuses all but
scalars and ``{"_json": text}`` anyway.
"""

_INTEGER_END: Final = 2**54
"""The first ``_long_uint`` of an integer value (tag 125) beyond +-(2^53 - 1), the integers a
browser holds exactly. The sign is bit 6 of the first byte, so the number has one bit less than
what ``_long_uint`` reads. Yjs throws on such a value or rounds it, depending on its length, and
writes it as a float or a bigint itself, as yrs does."""

_MAX_VAR_UINT_BYTES: Final = 10
_NOT_AN_ITEM: Final = (0x00, 0x0A)
"""Info bytes of a garbage-collected range and of a skip (a gap): a length and nothing else."""


class ClockRangeError(ProtocolError):
    """The update names a clock, or a range that ends, beyond ``MAX_CLOCK``."""


def _long_uint(data: bytes, pos: int, value: int) -> tuple[int, int]:
    """The rest of a var-uint whose first byte ``value`` (just before ``pos``) has the high bit
    set: ``(value, position after it)``."""
    value &= 0x7F
    shift = 7
    for _ in range(_MAX_VAR_UINT_BYTES - 1):
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, pos
        shift += 7
    raise ProtocolError("oversized var-uint")


def _skip_values(data: bytes, pos: int, count: int) -> int:
    """The position after ``count`` lib0 "any" values. Iterative; one step per value or key."""
    outer: list[tuple[int, bool]] = []
    keyed = False
    while True:
        if count == 0:
            if not outer:
                return pos
            count, keyed = outer.pop()
            continue
        count -= 1
        if keyed:
            length = data[pos]
            pos += 1
            if length >= 0x80:
                length, pos = _long_uint(data, pos, length)
            pos += length
        tag = data[pos]
        pos += 1
        if tag == 119 or tag == 116:  # string, bytes
            length = data[pos]
            pos += 1
            if length >= 0x80:
                length, pos = _long_uint(data, pos, length)
            pos += length
        elif tag == 125:  # integer
            length = data[pos]  # signed, with the same continuation bits
            pos += 1
            if length >= 0x80:
                length, pos = _long_uint(data, pos, length)
                if length >= _INTEGER_END:
                    raise ProtocolError("an integer beyond 53 bits")
        elif tag == 123 or tag == 122:  # float64, bigint
            pos += 8
        elif tag == 124:  # float32
            pos += 4
        elif tag == 118 or tag == 117:  # object, array
            length = data[pos]
            pos += 1
            if length >= 0x80:
                length, pos = _long_uint(data, pos, length)
            if length > len(data) - pos:
                raise ProtocolError("more values declared than there are bytes")
            if len(outer) >= MAX_VALUE_DEPTH:
                raise ProtocolError("a value is nested too deep")
            outer.append((count, keyed))
            count, keyed = length, tag == 118
        elif not 120 <= tag <= 127:  # true, false, null, undefined
            raise ProtocolError(f"unknown value {tag}")


def check_ranges(update: bytes, *, written_by_yrs: bool = False) -> None:
    """Walk an update (v1) and refuse what yrs cannot hold or reads differently from Yjs.

    Raises :class:`ClockRangeError` if any clock in the bytes, or the end of any range, is beyond
    ``MAX_CLOCK``: of a struct, of the ids a struct refers to (origins, parent), or of a delete
    range. Those are the clocks ``is_integrated`` cannot judge, because yrs has already misread
    them when it is asked (issue #345).

    Raises :class:`ProtocolError` for bytes that are not the v1 encoding *as Yjs 13 writes it*.
    The walk can vouch for clocks only while it, yrs and Yjs agree on where every struct begins,
    so everything on which they differ is refused: client ids beyond ``MAX_CLIENT_ID``, info bits
    and parent markers without a meaning, empty structs and delete ranges, content that Yjs 13 does
    not write or yrs misreads (legacy JSON content, of which yrs reads one string too many; XML
    hooks, weak links and other types of yrs alone), values nested deeper than ``MAX_VALUE_DEPTH``,
    trailing bytes, and two shapes that yrs reads and Yjs does not (issue #364): an integer value
    that needs more than 53 bits, and a subdocument whose options are not an object.
    So are two shapes that nobody writes and that corrupt yrs:

    - A client listed twice. yrs joins the two lists and then relies on their order; a struct whose
      clock is already taken is written over the one that is there, to which the document still
      points, and what follows is a panic or a crash of the process. Yjs reads only the second.
    - A section that is empty, or begins or ends with a gap (a *skip*, which only a merge writes,
      between two structs). yrs keeps an empty list for the client and panics when it next reads it.

    The length of a string is taken as its bytes, not its UTF-16 units (never more than those): an
    upper bound, so that text need not be decoded. The work is bounded by the length of the update:
    every step consumes at least one byte, no declared count is trusted beyond the bytes that are
    left, and only the client ids and the stack of ``_skip_values`` are kept.

    ``written_by_yrs`` is for a stored state (``Doc.get_update()``), never for what arrives: an
    empty string passes. yrs cuts a string by UTF-16 units but keeps it as UTF-8, so when a client
    inserts inside a surrogate pair (Yjs allows it), yrs writes the two halves as one whole
    character and one empty string. Such a state is what yrs itself made of accepted updates and
    reads again; its clocks are still judged.
    """
    try:
        end = _walk(update, not written_by_yrs)
    except IndexError:
        raise ProtocolError("truncated update") from None
    if end != len(update):  # beyond it: a declared length ran past the end
        raise ProtocolError("truncated update" if end > len(update) else "trailing bytes")


def _walk(data: bytes, strict: bool = True) -> int:
    """The position after the update; an ``IndexError`` or a position past the end: truncated.

    Not ``strict``: an empty string is let through (``check_ranges``, ``written_by_yrs``).

    One function, with the one-byte case of every number inline: it runs for every update.
    """
    uint = _long_uint
    sections = data[0]
    pos = 1
    if sections >= 0x80:
        sections, pos = uint(data, pos, sections)
    listed: set[int] = set()
    for _ in range(sections):
        structs = data[pos]
        pos += 1
        if structs >= 0x80:
            structs, pos = uint(data, pos, structs)
        client = data[pos]
        pos += 1
        if client >= 0x80:
            client, pos = uint(data, pos, client)
            if client > MAX_CLIENT_ID:
                raise ProtocolError("client id out of range")
        clock = data[pos]
        pos += 1
        if clock >= 0x80:
            clock, pos = uint(data, pos, clock)
        if clock > MAX_CLOCK:  # also when no struct follows
            raise ClockRangeError(f"clock {clock}")
        if client in listed:
            raise ProtocolError("a client listed twice")
        listed.add(client)
        gap = True  # as if one preceded: a section may not begin with a gap
        for _ in range(structs):
            info = data[pos]
            pos += 1
            if info in _NOT_AN_ITEM:
                length = data[pos]
                pos += 1
                if length >= 0x80:
                    length, pos = uint(data, pos, length)
                if info == 0x0A:
                    if gap:
                        raise ProtocolError("a gap that is not between two structs")
                    gap = True
                else:
                    gap = False
            else:
                gap = False
                if info & 0xC0:  # left origin, right origin: no parent is written
                    for flag in (0x80, 0x40):
                        if info & flag:
                            client = data[pos]
                            pos += 1
                            if client >= 0x80:
                                client, pos = uint(data, pos, client)
                                if client > MAX_CLIENT_ID:
                                    raise ProtocolError("client id out of range")
                            origin = data[pos]
                            pos += 1
                            if origin >= 0x80:
                                origin, pos = uint(data, pos, origin)
                                if origin > MAX_CLOCK:
                                    raise ClockRangeError(f"origin {origin}")
                else:
                    named = data[pos]
                    pos += 1
                    if named == 1:  # a root type's name
                        length = data[pos]
                        pos += 1
                        if length >= 0x80:
                            length, pos = uint(data, pos, length)
                        pos += length
                    elif named == 0:  # the item that holds the parent
                        client = data[pos]
                        pos += 1
                        if client >= 0x80:
                            client, pos = uint(data, pos, client)
                            if client > MAX_CLIENT_ID:
                                raise ProtocolError("client id out of range")
                        origin = data[pos]
                        pos += 1
                        if origin >= 0x80:
                            origin, pos = uint(data, pos, origin)
                            if origin > MAX_CLOCK:
                                raise ClockRangeError(f"parent {origin}")
                    else:
                        raise ProtocolError(f"unknown parent marker {named}")
                    if info & 0x20:  # the key in the parent
                        length = data[pos]
                        pos += 1
                        if length >= 0x80:
                            length, pos = uint(data, pos, length)
                        pos += length
                content = info & 0x1F
                length = 1
                if content == 4:  # string
                    length = data[pos]
                    pos += 1
                    if length >= 0x80:
                        length, pos = uint(data, pos, length)
                    pos += length
                elif content == 8:  # "any" values
                    length = data[pos]
                    pos += 1
                    if length >= 0x80:
                        length, pos = uint(data, pos, length)
                    if length > len(data) - pos:
                        raise ProtocolError("more values declared than there are bytes")
                    pos = _skip_values(data, pos, length)
                elif content == 7:  # a shared type
                    kind = data[pos]
                    pos += 1
                    if kind == 3:  # an XML element has a name
                        name = data[pos]
                        pos += 1
                        if name >= 0x80:
                            name, pos = uint(data, pos, name)
                        pos += name
                    elif kind not in (0, 1, 2, 4, 6):
                        raise ProtocolError(f"unsupported type {kind}")
                elif content == 1:  # deleted: a length
                    length = data[pos]
                    pos += 1
                    if length >= 0x80:
                        length, pos = uint(data, pos, length)
                elif content in (3, 5, 6, 9):  # binary, embed, format, subdocument
                    for _ in range(2 if content == 6 else 1):
                        name = data[pos]
                        pos += 1
                        if name >= 0x80:
                            name, pos = uint(data, pos, name)
                        pos += name
                    if content == 9:
                        if data[pos] != 118:  # Yjs reads fields of it, and throws on null
                            raise ProtocolError("the options of a subdocument are not an object")
                        pos = _skip_values(data, pos, 1)
                else:
                    raise ProtocolError(f"unsupported content {content}")
            if length == 0 and (strict or info & 0x1F != 4):
                raise ProtocolError("an empty struct")
            clock += length
            if clock > MAX_CLOCK:
                raise ClockRangeError(f"a struct ends at {clock}")
        if gap:  # the last struct is one, or there is none
            raise ProtocolError("a client's section ends without a struct")
    listed.clear()
    sections = data[pos]
    pos += 1
    if sections >= 0x80:
        sections, pos = uint(data, pos, sections)
    for _ in range(sections):
        client = data[pos]
        pos += 1
        if client >= 0x80:
            client, pos = uint(data, pos, client)
            if client > MAX_CLIENT_ID:
                raise ProtocolError("client id out of range")
        if client in listed:
            raise ProtocolError("a client listed twice in the delete set")
        listed.add(client)
        ranges = data[pos]
        pos += 1
        if ranges >= 0x80:
            ranges, pos = uint(data, pos, ranges)
        for _ in range(ranges):
            clock = data[pos]
            pos += 1
            if clock >= 0x80:
                clock, pos = uint(data, pos, clock)
            length = data[pos]
            pos += 1
            if length >= 0x80:
                length, pos = uint(data, pos, length)
            if length == 0:
                raise ProtocolError("an empty delete range")
            if clock + length > MAX_CLOCK:
                raise ClockRangeError(f"a delete range ends at {clock + length}")
    return pos


def check_update(update: bytes) -> None:
    """Raise :class:`ProtocolError` unless ``update`` is a Yjs update (v1) that yrs can hold.

    :class:`ClockRangeError` for clocks out of range. The walk comes first: yrs is given only
    bytes that ``check_ranges`` has passed, and then decides what the walk skips (UTF-8, JSON).
    """
    check_ranges(update)
    try:
        pycrdt.merge_updates(update)
    except Exception as exc:  # yrs reports every decoding failure as ValueError
        raise ProtocolError(f"not a Yjs update: {exc}") from exc


def is_integrated(doc: pycrdt.Doc[Any], update: bytes) -> bool:
    """Return whether ``doc`` holds everything in ``update`` (nothing of it is pending).

    ``update`` must have passed ``check_ranges``: yrs integrates a struct 2^31 or more ahead of its
    client with a gap, wraps the state vector at 2^32 - 1, and cuts higher clocks to 32 bits, and
    then has nothing left to report here (issue #345).

    True when every struct of the update is below the document's state vector and every range
    of its delete set targets structs the document has. Errs on the side of ``False``.
    """
    state = doc.get_state()
    try:
        rest = pycrdt.get_update(update, state)
        if not rest or rest[0] != 0:
            return False  # structs beyond the document's state: waiting for a dependency
        known = decode_state_vector(state)
        reader = _Reader(rest)
        reader.var_uint()  # the zero struct-block count
        for _ in range(reader.var_uint()):
            client_id = reader.var_uint()
            for _ in range(reader.var_uint()):
                clock = reader.var_uint()
                length = reader.var_uint()
                if clock + length > known.get(client_id, 0):
                    return False  # deletes something the document does not have yet
    except Exception:
        return False
    return True
