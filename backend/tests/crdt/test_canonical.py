"""The merge-independent comparison of two replays (contract 1.8c §3 item 1, §10.1 item 8)."""

from __future__ import annotations

import base64
import json
import random
from pathlib import Path

import pytest
from pycrdt import Array, Doc, Map, Text

from lae.crdt.protocol import decode_state_vector
from lae.crdt.rooms import replay
from lae.projection import project
from tests.crdt.canonical import canonical
from tests.crdt.helpers import crafted_update, placement, section, var_uint

FIXTURE = Path(__file__).parent / "fixtures" / "one_lineage_two_encodings.json"


def load_fixture() -> tuple[list[bytes], bytes, bytes]:
    """``(lineage, one encoding, the other)``: 8 stored updates of a fuzz run, and the two
    encodings yrs 0.28 replays them into."""
    fixture = json.loads(FIXTURE.read_text())
    one, other = (base64.b64decode(data) for data in fixture["encodings"])
    return [base64.b64decode(data) for data in fixture["lineage"]], one, other


def test_two_encodings_of_one_lineage_differ_in_bytes_and_not_in_canonical_form() -> None:
    lineage, one, other = load_fixture()
    assert (len(one), len(other)) == (14_915, 14_917)
    assert one != other
    assert canonical(one) == canonical(other)

    # The recorded encodings are what the lineage replays into, whichever of them (or, with
    # another pycrdt, whatever other grouping) this process produces.
    placed = placement(replay(lineage))
    assert placed.count("<") > 50  # the marks show
    for _ in range(20):
        doc = replay(lineage)
        form = canonical(doc.get_update())
        assert form == canonical(one)
        assert form.state_vector() == decode_state_vector(doc.get_state())
        assert project(doc) == project(replay([one])) == project(replay([other]))
        assert placement(doc) == placed  # merged differently, but nothing is placed differently


def test_a_changed_encoding_has_another_canonical_form() -> None:
    """The form ignores block boundaries only: any single bit changed in an encoding (an id, an
    origin, a parent, a key, content, a deletion) is refused by the decoder or shows."""
    _lineage, one, _other = load_fixture()
    form = canonical(one)
    rng = random.Random(226)
    decoded = 0
    for position in rng.sample(range(len(one)), 4_000):
        changed = bytearray(one)
        changed[position] ^= 1 << rng.randrange(8)
        try:
            other = canonical(bytes(changed))
        except ValueError:
            continue
        decoded += 1
        assert other != form, f"byte {position}"
    assert decoded > 1_000  # most changes still decode, so the comparison is what caught them


def test_the_canonical_form_reads_every_kind_of_content_yrs_writes() -> None:
    doc: Doc = Doc()
    root = doc.get("record", type=Map)
    values = [None, True, False, 1, -70_000, 1.5, "é𝄞", b"\x00\x01", [1, {"k": "v"}], {"a": [None]}]
    for index, value in enumerate(values):
        root[f"v{index}"] = value
    root["text"] = text = Text("a𝄞b")
    text.insert(0, "xy")
    text.format(0, 2, {"bold": True})
    text.insert_embed(1, {"image": "x"})
    root["array"] = array = Array([1, "two", Map({"three": 3})])
    del array[0]
    root["doc"] = Doc()
    update = doc.get_update()
    form = canonical(update)
    assert form.state_vector() == decode_state_vector(doc.get_state())
    kinds = {item[1] for items in form.items.values() for item in items}
    assert kinds >= {"any", "string", "type", "format", "embed", "doc", "deleted"}


def test_a_huge_run_without_content_costs_nothing() -> None:
    """A mutated or crafted update can declare billions of garbage-collected items in 11 bytes."""
    lineage, _one, _other = load_fixture()
    huge = crafted_update(section(7, 0, b"\x00" + var_uint(2**31)))
    doc, other = replay([*lineage, huge]), replay([*lineage, huge])
    form = canonical(doc.get_update())
    assert len(form.items[7]) == 1 and form.state_vector()[7] == 2**31
    assert placement(doc) == placement(other)


@pytest.mark.parametrize("update", [b"", b"\x01", b"\x00\x00\x00", b"\x01\x01\x05\x00\x1f"])
def test_what_is_not_a_whole_encoding_is_refused(update: bytes) -> None:
    with pytest.raises(ValueError):
        canonical(update)
