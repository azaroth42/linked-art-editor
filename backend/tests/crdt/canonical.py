"""A form of ``Doc.get_update()`` that does not depend on how yrs merged its blocks.

yrs stores consecutive items of one client as one *block* when it can, and 0.28 does not always
merge the same ones: two replays of the same updates can encode the same document in different
bytes (contract 1.8c §10.1 item 8). ``canonical(update)`` decodes the whole encoding and keeps
everything in it except the block boundaries and the order of the client sections:

- ``items``: per client, every item of length one, in clock order from 0:
  ``(clock, kind, left origin, right origin, parent, parent key, has parent key, content)``.
  A block of ``n`` items is split as yrs itself splits one: the first item keeps the block's left
  origin and parent; each later item has the item before it as left origin and, having one, no
  encoded parent; all have the block's right origin and parent-key flag. Content is the raw bytes
  of one "any" or JSON value, one UTF-16 code unit of a string, or the whole of a content of
  length one (a nested type's reference, an embed, a format, binary, a subdocument).
- ``deletes``: per client, the deleted clocks as maximal ranges.

Items without content (garbage-collected or deleted) are kept as maximal runs instead of one by
one, because a crafted length may be huge. A run is extended by the next block only if that block
says of its items exactly what the split above would, so this is the same comparison.

Equal forms mean the same items (ids, origins, parents, keys, content) and the same deletions: from
the form the encoding can be written again up to block boundaries and section order. The decoder
is strict: unknown content, a gap in the clocks, a client listed twice or trailing bytes raise, so
nothing is skipped silently.

What neither the form nor the bytes say is where yrs *placed* an item among its siblings. (The
bytes could hint at it: yrs merges only blocks that are next to each other.) That is compared
separately: the projection shows it for visible items after every write, and
``tests.crdt.helpers.placement`` reads it for all items, deleted ones included, where a document
may be written to.
"""

from __future__ import annotations

from typing import Any, NamedTuple

Id = tuple[int, int]


class Canonical(NamedTuple):
    items: dict[int, list[tuple[Any, ...]]]
    deletes: dict[int, list[tuple[int, int]]]

    def state_vector(self) -> dict[int, int]:
        """The next clock per client, as the items add up to it."""
        clocks = {}
        for client, items in self.items.items():
            clock, kind, *_rest, content = items[-1]
            clocks[client] = clock + (content if kind in ("gc", "deleted") else 1)
        return clocks


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def byte(self) -> int:
        return self.take(1)[0]

    def uint(self) -> int:
        value = shift = 0
        while True:
            byte = self.byte()
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    def take(self, length: int) -> bytes:
        if self.pos + length > len(self.data):
            raise ValueError("truncated update")
        self.pos += length
        return self.data[self.pos - length : self.pos]

    def buffer(self) -> bytes:
        return self.take(self.uint())

    def id(self) -> Id:
        return self.uint(), self.uint()

    def any(self) -> bytes:
        """The raw bytes of one lib0 "any" value."""
        start = self.pos
        self._skip_any()
        return self.data[start : self.pos]

    def _skip_any(self) -> None:
        tag = self.byte()
        if tag in (127, 126, 121, 120):  # undefined, null, false, true
            return
        if tag == 125:  # a signed var-int: the same continuation bits as a var-uint
            while self.byte() >= 0x80:
                pass
        elif tag in (124, 123, 122):  # float32, float64, bigint
            self.take({124: 4, 123: 8, 122: 8}[tag])
        elif tag in (119, 116):  # string, bytes
            self.buffer()
        elif tag == 118:  # object
            for _ in range(self.uint()):
                self.buffer()
                self._skip_any()
        elif tag == 117:  # array
            for _ in range(self.uint()):
                self._skip_any()
        else:
            raise ValueError(f"unknown any tag {tag}")


def _content(reader: _Reader, ref: int) -> tuple[str, list[Any]]:
    """``(kind, one entry per item)`` of a block that has content."""
    if ref == 2:
        return "json", [reader.buffer() for _ in range(reader.uint())]
    if ref == 3:
        return "binary", [reader.buffer()]
    if ref == 4:
        text = reader.buffer().decode().encode("utf-16-le")
        return "string", [text[i : i + 2] for i in range(0, len(text), 2)]
    if ref == 5:
        return "embed", [reader.buffer()]
    if ref == 6:
        return "format", [(reader.buffer(), reader.buffer())]
    if ref == 7:
        kind = reader.uint()
        if kind not in (0, 1, 2, 3, 4, 5, 6):
            raise ValueError(f"unknown type reference {kind}")
        return "type", [(kind, reader.buffer() if kind in (3, 5) else b"")]  # XML names
    if ref == 8:
        return "any", [reader.any() for _ in range(reader.uint())]
    if ref == 9:
        return "doc", [(reader.buffer(), reader.any())]
    raise ValueError(f"unknown content {ref}")


def _block(reader: _Reader, client: int, clock: int, items: list[tuple[Any, ...]]) -> int:
    """Append the items of the next block, which starts at ``clock``; return the next clock."""
    info = reader.byte()
    ref = info & 0x1F
    last = items[-1] if items else None
    if ref == 0:  # garbage-collected: a length, and nothing else is known of it
        if info:
            raise ValueError("a garbage-collected block with flags")
        length = reader.uint()
        if last is not None and last[1] == "gc":
            items[-1] = (*last[:-1], last[-1] + length)
        else:
            items.append((clock, "gc", None, None, None, None, False, length))
        return clock + length
    left = reader.id() if info & 0x80 else None
    right = reader.id() if info & 0x40 else None
    keyed = bool(info & 0x20)
    parent: bytes | Id | None = None
    key: bytes | None = None
    if left is None and right is None:  # only then are the parent and its key encoded
        named = reader.byte()
        if named > 1:
            raise ValueError(f"unknown parent marker {named}")
        parent = reader.buffer() if named else reader.id()  # a root type's name, or an item
        key = reader.buffer() if keyed else None
    if ref == 1:  # deleted: a length
        length = reader.uint()
        if (
            last is not None
            and last[1] == "deleted"
            and left == (client, clock - 1)
            and (last[3], last[6]) == (right, keyed)
        ):
            items[-1] = (*last[:-1], last[-1] + length)
        else:
            items.append((clock, "deleted", left, right, parent, key, keyed, length))
        return clock + length
    kind, contents = _content(reader, ref)
    if not contents:
        raise ValueError("a block without items")
    for offset, content in enumerate(contents):
        if offset:
            left, parent, key = (client, clock + offset - 1), None, None
        items.append((clock + offset, kind, left, right, parent, key, keyed, content))
    return clock + len(contents)


def canonical(update: bytes) -> Canonical:
    """The merge-independent form of a whole document's ``get_update()`` (v1)."""
    reader = _Reader(update)
    items: dict[int, list[tuple[Any, ...]]] = {}
    for _ in range(reader.uint()):
        blocks, client, clock = reader.uint(), reader.uint(), reader.uint()
        if client in items or clock != 0 or not blocks:
            raise ValueError("not the encoding of a whole document")
        items[client] = []
        for _ in range(blocks):
            clock = _block(reader, client, clock, items[client])
    deletes: dict[int, list[tuple[int, int]]] = {}
    for _ in range(reader.uint()):
        client = reader.uint()
        if client in deletes:
            raise ValueError("a client twice in the delete set")
        merged: list[tuple[int, int]] = []
        for start, length in sorted((reader.uint(), reader.uint()) for _ in range(reader.uint())):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], start + length))
            else:
                merged.append((start, start + length))
        deletes[client] = merged
    if reader.pos != len(update):
        raise ValueError("trailing bytes")
    return Canonical(items, deletes)
