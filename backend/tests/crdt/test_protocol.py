"""``lae.crdt.protocol``: awareness codec, update validation, integration check."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import pytest
from pycrdt import Awareness, Doc, Map, Text

from lae.crdt import protocol
from lae.crdt.protocol import (
    EMPTY_UPDATE,
    MAX_CLIENT_ID,
    MAX_CLOCK,
    MAX_VALUE_DEPTH,
    ClockRangeError,
    ProtocolError,
    YrsPanicError,
    check_ranges,
    check_update,
    decode_awareness,
    decode_state_vector,
    encode_awareness,
    frame_payload,
    is_integrated,
    panics_raised,
)
from tests.crdt.helpers import (
    HOSTILE_CLIENT,
    STRING_OK,
    any_integer,
    crafted_update,
    delete_set,
    gc_block,
    item_between,
    root_item,
    section,
    skip_block,
    subdocument,
    var_string,
    var_uint,
)


def text_updates() -> list[bytes]:
    """Updates typing ``abc`` one letter at a time, then deleting the ``b``."""
    doc: Doc[Any] = Doc()
    text = doc.get("t", type=Text)
    updates: list[bytes] = []
    doc.observe(lambda event: updates.append(event.update))
    text += "a"
    text += "b"
    text += "c"
    del text[1]
    return updates


def text_of(doc: Doc[Any]) -> str:
    return str(doc.get("t", type=Text))


def test_awareness_codec_matches_pycrdt() -> None:
    doc: Doc[Any] = Doc()
    awareness = Awareness(doc)
    awareness.set_local_state({"user": {"name": "Ada ✓"}, "n": 1})
    encoded = awareness.encode_awareness_update([doc.client_id])
    entries = decode_awareness(encoded)
    assert entries == [(doc.client_id, 1, {"user": {"name": "Ada ✓"}, "n": 1})]
    other = Awareness(Doc())
    other.apply_awareness_update(encode_awareness(entries), "test")
    assert other.states[doc.client_id] == {"user": {"name": "Ada ✓"}, "n": 1}


def test_awareness_null_and_non_object_states_decode_as_leaving() -> None:
    payload = encode_awareness([(7, 3, None)])
    assert decode_awareness(payload) == [(7, 3, None)]
    not_an_object = b"\x01\x07\x03\x02[]"
    assert decode_awareness(not_an_object) == [(7, 3, None)]


@pytest.mark.parametrize(
    "payload", [b"", b"\x02\x01\x01\x02{}", b"\x01\x01\x01\x05{}", b"\x01\x01\x01\x01{"]
)
def test_malformed_awareness_is_rejected(payload: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode_awareness(payload)


def test_frame_payload_checks_the_length() -> None:
    assert frame_payload(b"\x03abc") == b"abc"
    with pytest.raises(ProtocolError):
        frame_payload(b"\x05abc")
    with pytest.raises(ProtocolError):
        frame_payload(b"")


@pytest.mark.parametrize("update", [b"", b"\x00", b"\x01", b"not an update"])
def test_check_update_rejects_bytes_that_are_not_an_update(update: bytes) -> None:
    with pytest.raises(ProtocolError):
        check_update(update)


def test_check_update_accepts_real_updates() -> None:
    check_update(EMPTY_UPDATE)
    for update in text_updates():
        check_update(update)


def test_state_vector_decodes_to_clocks() -> None:
    doc: Doc[Any] = Doc()
    doc.get("t", type=Text).insert(0, "abc")
    assert decode_state_vector(doc.get_state()) == {doc.client_id: 3}


def test_is_integrated_for_updates_applied_in_order() -> None:
    updates = text_updates()
    doc: Doc[Any] = Doc()
    for update in updates:
        doc.apply_update(update)
        assert is_integrated(doc, update)
    assert all(is_integrated(doc, update) for update in updates)
    assert text_of(doc) == "ac"


def test_is_integrated_sees_a_struct_waiting_for_its_dependency() -> None:
    insert_a, insert_b, insert_c, _delete_b = text_updates()
    doc: Doc[Any] = Doc()
    doc.apply_update(insert_c)
    assert text_of(doc) == ""
    assert not is_integrated(doc, insert_c)
    doc.apply_update(insert_a)
    assert not is_integrated(doc, insert_c)
    doc.apply_update(insert_b)
    assert is_integrated(doc, insert_c)
    assert text_of(doc) == "abc"


def test_is_integrated_sees_a_delete_waiting_for_its_target() -> None:
    insert_a, insert_b, _insert_c, delete_b = text_updates()
    doc: Doc[Any] = Doc()
    doc.apply_update(insert_a)
    doc.apply_update(delete_b)
    assert not is_integrated(doc, delete_b)
    doc.apply_update(insert_b)
    assert is_integrated(doc, delete_b)
    assert text_of(doc) == "a"


def test_doc_get_update_drops_pending_parts() -> None:
    """The measured pycrdt behaviour that invariant 4 of ``lae.crdt.rooms`` exists for."""
    insert_a, insert_b, _insert_c, delete_b = text_updates()
    doc: Doc[Any] = Doc()
    doc.apply_update(insert_a)
    doc.apply_update(delete_b)  # pending: its target has not arrived
    restored: Doc[Any] = Doc()
    restored.apply_update(doc.get_update())
    restored.apply_update(insert_b)
    assert text_of(restored) == "ab", "pycrdt now keeps pending deletes: revisit Room._compact"


def test_the_module_docstring_describes_the_completeness_check() -> None:
    """Contract 1.8c §6 test 15: compaction no longer keeps or merges pending updates."""
    text = " ".join((protocol.__doc__ or "").split())
    assert "merges it into the compacted state" not in text
    assert "Compaction therefore" not in text
    assert "``is_integrated`` is the completeness check of ``lae.crdt.rooms`` invariant 9" in text
    assert "never rebuilt from ``get_update()``" in text
    assert "(``lae.crdt.rooms`` invariant 10)" in text


# -- check_ranges (issue #345) ------------------------------------------------------------------

ITEM = root_item("dimension", STRING_OK)
BEYOND = [2**31, 2**31 + 1, 2**32 - 2, 2**32 - 1, 2**32, 2**32 + 1, 2**35, 2**53, 2**63]
"""Every row of the issue's table from 2^31 on, and clocks yrs folds onto small ones."""


def deleted_block(length: int) -> bytes:
    """An item of the root map whose content is deleted: only its length is written."""
    return bytes([0x01 | 0x20, 1]) + var_string("record") + var_string("k") + var_uint(length)


def item_in(parent: tuple[int, int]) -> bytes:
    """An item under the key "k" of the map that the item ``parent`` holds."""
    ids = var_uint(parent[0]) + var_uint(parent[1])
    return bytes([0x08 | 0x20, 0]) + ids + var_string("k") + var_uint(1) + STRING_OK


def one(struct: bytes, clock: int = 0) -> bytes:
    return crafted_update(section(HOSTILE_CLIENT, clock, struct))


@pytest.mark.parametrize("clock", [0, 1, 127, 128, 2**28, MAX_CLOCK - 1])
def test_clocks_up_to_the_bound_pass(clock: int) -> None:
    for update in (
        one(ITEM, clock),
        one(gc_block(clock + 1)),
        one(deleted_block(clock + 1)),
        one(item_between((7, clock), (8, clock), STRING_OK)),
        one(item_in((7, clock))),
        b"\x00" + delete_set(7, (clock, 1)),
        b"\x00" + delete_set(7, (0, clock + 1)),
    ):
        check_update(update)


@pytest.mark.parametrize("clock", BEYOND)
def test_clocks_beyond_the_bound_are_out_of_range(clock: int) -> None:
    for update in (
        one(ITEM, clock),
        one(gc_block(clock)),
        one(deleted_block(clock)),
        one(item_between((7, clock), (8, 0), STRING_OK)),
        one(item_between((7, 0), (8, clock), STRING_OK)),
        one(item_in((7, clock))),
        b"\x00" + delete_set(7, (clock, 1)),
        b"\x00" + delete_set(7, (0, clock)),
    ):
        with pytest.raises(ClockRangeError):
            check_update(update)


def test_the_bound_is_on_the_end_not_only_on_the_clock() -> None:
    check_ranges(one(ITEM, MAX_CLOCK - 1))
    for update in (
        one(ITEM, MAX_CLOCK),
        crafted_update(section(HOSTILE_CLIENT, 0, gc_block(MAX_CLOCK), ITEM)),
        crafted_update(section(HOSTILE_CLIENT, 1, gc_block(MAX_CLOCK - 1), gc_block(1))),
        b"\x00" + delete_set(7, (1, MAX_CLOCK)),
    ):
        with pytest.raises(ClockRangeError):
            check_ranges(update)


def test_a_gap_counts_towards_the_end() -> None:
    """A gap moves the client's clock like a struct: what follows it must still end in range."""
    check_ranges(crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(MAX_CLOCK - 2), ITEM)))
    for update in (
        crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(MAX_CLOCK - 1), ITEM)),
        crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(MAX_CLOCK), ITEM)),
        crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(2**32), ITEM)),
    ):
        with pytest.raises(ClockRangeError):
            check_ranges(update)


SPLIT_PAIR = [
    bytes.fromhex(update)
    for update in (
        "010105000401017408f09f9880f09f988000",
        "01010504c405000501017800",
        "01010505c405010502017900",
    )
]
"""Written by Yjs 13.6.33 as client 5: the root text ``t`` becomes two emoji, then ``x`` is
inserted at UTF-16 index 1 (inside the first surrogate pair) and ``y`` at index 3."""


def test_a_state_yrs_wrote_after_a_cut_surrogate_pair_passes_as_a_state_only() -> None:
    """yrs writes one half of the pair as an empty string. Nobody may send that, but a stored
    state holds it, and refusing it there would freeze a draft made of accepted updates."""
    doc: Doc[Any] = Doc()
    for update in SPLIT_PAIR:
        check_update(update)
        doc.apply_update(update)
        assert is_integrated(doc, update)
    state = doc.get_update()
    with pytest.raises(ProtocolError, match="an empty struct"):
        check_ranges(state)
    check_ranges(state, written_by_yrs=True)
    for end in range(len(state)):
        with pytest.raises(ProtocolError):
            check_ranges(state[:end], written_by_yrs=True)


def test_a_state_is_still_judged_for_its_clocks_and_its_other_shapes() -> None:
    empty_string = bytes([0x84, 7, 0, 0])
    check_ranges(one(empty_string), written_by_yrs=True)
    for update in (
        one(ITEM, 2**31),
        one(empty_string, 2**31),
        crafted_update(section(HOSTILE_CLIENT, 0, empty_string, gc_block(MAX_CLOCK), ITEM)),
        b"\x00" + delete_set(7, (1, MAX_CLOCK)),
    ):
        with pytest.raises(ClockRangeError):
            check_ranges(update, written_by_yrs=True)
    for update in (
        one(gc_block(0)),
        one(bytes([0x88, 7, 0, 0])),
        crafted_update(section(HOSTILE_CLIENT, 1, ITEM), section(HOSTILE_CLIENT, 0, ITEM)),
        crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(1))),
        b"\x00" + delete_set(7, (0, 0)),
    ):
        with pytest.raises(ProtocolError) as refused:
            check_ranges(update, written_by_yrs=True)
        assert not isinstance(refused.value, ClockRangeError)


def test_what_yrs_makes_of_the_clocks_that_are_refused() -> None:
    """Why ``is_integrated`` cannot do this (issue #345). If it fails, pycrdt has changed: see
    whether ``check_ranges`` is still needed."""
    seen = {}
    for clock in (1, 2**31, 2**31 + 1, 2**32 - 1, 2**32):
        doc: Doc[Any] = Doc()
        doc.apply_update(one(ITEM, clock))
        state = decode_state_vector(doc.get_state()).get(HOSTILE_CLIENT, 0)
        seen[clock] = (state, is_integrated(doc, one(ITEM, clock)))
    assert seen == {
        1: (0, False),
        2**31: (0, False),
        2**31 + 1: (2**31 + 2, True),
        2**32 - 1: (0, True),
        2**32: (1, True),
    }


NESTED = bytes([117, 1])


@pytest.mark.parametrize(
    ("what", "update"),
    {
        "a client id Yjs cannot read": crafted_update(section(MAX_CLIENT_ID + 1, 0, ITEM)),
        "... in an origin": one(item_between((MAX_CLIENT_ID + 1, 0), (7, 0), STRING_OK)),
        "... in a parent": one(item_in((MAX_CLIENT_ID + 1, 0))),
        "... in the delete set": b"\x00" + delete_set(MAX_CLIENT_ID + 1, (0, 1)),
        "a client listed twice": crafted_update(
            section(HOSTILE_CLIENT, 1, ITEM), section(HOSTILE_CLIENT, 0, ITEM)
        ),
        "a client twice in the delete set": b"\x00\x02" + delete_set(7, (0, 1))[1:] * 2,
        "a section without structs": crafted_update(section(HOSTILE_CLIENT, 0)),
        "only a gap": one(skip_block(1)),
        "a gap first": crafted_update(section(HOSTILE_CLIENT, 0, skip_block(1), ITEM)),
        "a gap last": crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(1))),
        "an empty struct": one(gc_block(0)),
        "an empty string": one(bytes([0x84, 7, 0, 0])),
        "no values": one(bytes([0x88, 7, 0, 0])),
        "an empty delete range": b"\x00" + delete_set(7, (0, 0)),
        "flags on a garbage-collected range": one(bytes([0x20, 1])),
        "flags on a gap": crafted_update(section(HOSTILE_CLIENT, 0, ITEM, b"\x2a\x01", ITEM)),
        "an info bit without a meaning": one(bytes([0x98, 7, 0, 1]) + STRING_OK),
        "a parent marker yrs cuts to 1": one(
            bytes([0x28]) + var_uint(2**32 + 1) + ITEM[2:]  # Yjs reads an item's id here
        ),
        "legacy JSON content": one(bytes([0x82, 7, 0, 1]) + var_string("1") * 2),
        "an XML hook": one(bytes([0x87, 7, 0, 5]) + var_string("h")),
        "a weak link": one(bytes([0x87, 7, 0, 7, 0])),
        "an unknown content": one(bytes([0x8B, 7, 0, 1])),
        "an unknown value": one(bytes([0x88, 7, 0, 1, 115])),
        "a value nested too deep": one(
            bytes([0x88, 7, 0, 1]) + NESTED * (MAX_VALUE_DEPTH + 1) + b"\x7e"
        ),
        "trailing bytes": one(ITEM) + b"\x00",
        "a var-uint that does not end": b"\x80" * 20 + b"\x00\x00",
        "more sections than bytes": var_uint(2**31) + b"\x00",
        "more structs than bytes": b"\x01" + var_uint(2**31) + b"\x07\x00",
        "more values than bytes": one(bytes([0x88, 7, 0]) + var_uint(2**31)),
        "more values than bytes in a value": one(bytes([0x88, 7, 0, 1, 117]) + var_uint(2**31)),
        "a string longer than the update": one(bytes([0x84, 7, 0]) + var_uint(2**31 - 9) + b"a"),
        "more delete ranges than bytes": b"\x00\x01\x07" + var_uint(2**31),
    }.items(),
)
def test_what_yrs_and_yjs_read_differently_is_not_an_update(what: str, update: bytes) -> None:
    with pytest.raises(ProtocolError) as refused:
        check_ranges(update)
    assert not isinstance(refused.value, ClockRangeError), what
    with pytest.raises(ProtocolError):
        check_update(update)


def test_a_gap_between_two_structs_passes() -> None:
    """What ``mergeUpdates`` writes; whether the gap can be filled is ``is_integrated``'s matter."""
    check_update(crafted_update(section(HOSTILE_CLIENT, 0, ITEM, skip_block(3), ITEM)))


def test_a_deeply_nested_value_does_not_reach_yrs() -> None:
    """yrs recurses without a limit: 60 KB of this overflow its stack and kill the process, so if
    ``check_update`` asked yrs first, this would not fail but end the test run."""
    with pytest.raises(ProtocolError, match="nested too deep"):
        check_update(one(bytes([0x88, 7, 0, 1]) + NESTED * 200_000 + b"\x7e"))
    check_update(one(bytes([0x88, 7, 0, 1]) + NESTED * MAX_VALUE_DEPTH + b"\x7e"))


LARGEST = 2**53 - 1
"""The largest integer a browser holds exactly (``Number.MAX_SAFE_INTEGER``)."""


def test_an_integer_a_browser_cannot_hold_is_not_an_update() -> None:
    """Issue #364. From 2^60 or so on Yjs throws ``Integer out of Range``; just above 2^53 it
    rounds, so that the browser and the server would hold different numbers."""
    for size in (0, 1, 63, 64, 2**31, 2**32, LARGEST - 1, LARGEST):
        for value in (size, -size):
            for number in (any_integer(value), b"\x75\x01" + any_integer(value)):
                check_update(one(root_item("dimension", number)))
                check_ranges(one(root_item("dimension", number)), written_by_yrs=True)
    for size in (LARGEST + 1, LARGEST + 2, 2**54, 2**55, 2**60 - 2, 2**62, 2**63 - 1, 2**68):
        for value in (size, -size):
            for number in (
                any_integer(value),
                b"\x75\x01" + any_integer(value),  # in a list
                b"\x76\x01" + var_string("k") + any_integer(value),  # in an object
            ):
                with pytest.raises(ProtocolError, match="an integer beyond 53 bits") as refused:
                    check_update(one(root_item("dimension", number)))
                assert not isinstance(refused.value, ClockRangeError)


@pytest.mark.parametrize(
    ("example", "refusal"),
    [
        ("AQGTIQAoAQZyZWNvcmQJZGltZW5zaW9uAX3u//////////8PAA==", "an integer beyond 53 bits"),
        ("AQGSIQApAQVvdGhlcgFrAWd+AA==", "the options of a subdocument are not an object"),
    ],
)
def test_the_examples_of_issue_364_are_refused(example: str, refusal: str) -> None:
    """The two updates the issue names, as a room accepted them on ``d17e0e5``."""
    with pytest.raises(ProtocolError, match=refusal):
        check_update(base64.b64decode(example))


def test_a_subdocument_has_an_object_as_its_options() -> None:
    """Issue #364. Yjs throws on ``null`` and ``undefined``, and writes nothing but an object."""
    for options in (b"\x76\x00", b"\x76\x01" + var_string("gc") + b"\x79"):
        check_update(one(subdocument(options)))
    for options in (b"\x7e", b"\x7f", b"\x78", b"\x75\x00", any_integer(5), STRING_OK):
        with pytest.raises(ProtocolError, match="options of a subdocument"):
            check_update(one(subdocument(options)))
    with pytest.raises(ProtocolError, match="truncated"):
        check_ranges(one(subdocument(b""))[:-1])


def test_what_yrs_writes_for_both_shapes_passes() -> None:
    """The state of a document that holds them already, and the values a ``pycrdt`` client sets:
    yrs writes large integers as floats and bigints, and options as an object."""
    crafted = [one(root_item("k", any_integer(v))) for v in (2**53, 2**53 + 1, 2**60 - 2, -(2**62))]
    for update in [*crafted, one(subdocument(b"\x7e")), one(subdocument(b"\x7f"))]:
        doc: Doc[Any] = Doc()
        doc.apply_update(update)
        check_ranges(doc.get_update(), written_by_yrs=True)
        check_update(doc.get_update())
    honest: Doc[Any] = Doc()
    root = honest.get("record", type=Map)
    for power in (31, 32, 52, 53, 54, 60, 62):
        for offset in (-1, 0, 1):
            root[f"{power} {offset}"] = 2**power + offset
            root[f"-{power} {offset}"] = -(2**power) - offset
    root["subdocument"] = Doc()
    check_update(honest.get_update())


YJS_UPDATES = json.loads((Path(__file__).parent / "fixtures" / "yjs_updates.json").read_text())[
    "updates"
]


@pytest.mark.parametrize("name", YJS_UPDATES)
def test_everything_yjs_writes_passes(name: str) -> None:
    """The encoder of the browser itself (``scripts/crdt/yjs_updates.mjs``): every content."""
    update = base64.b64decode(YJS_UPDATES[name])
    check_update(update)
    for end in range(len(update)):  # and it is read to the last byte
        with pytest.raises(ProtocolError):
            check_ranges(update[:end])


def test_the_walk_takes_time_in_proportion_to_the_bytes() -> None:
    """No few bytes that make much work: 1 MiB of the densest shapes. The bound is generous (it
    takes some 30 to 60 ms); a quadratic walk would take minutes."""
    size = 2**20
    dense = [
        crafted_update(section(HOSTILE_CLIENT, 0, *[gc_block(1)] * (size // 2))),
        one(bytes([0x88, 7, 0]) + var_uint(size) + b"\x7f" * size),
        one(bytes([0x88, 7, 0]) + var_uint(size // 2) + b"\x75\x00" * (size // 2)),
        b"\x00" + delete_set(7, *[(0, 1)] * (size // 2)),
        crafted_update(*(section(n, 0, gc_block(1)) for n in range(size // 7))),
    ]
    for update in dense:
        started = time.process_time()
        check_ranges(update)
        assert time.process_time() - started < 5


def test_a_panic_is_raised_as_an_ordinary_exception() -> None:
    """The document of issue #345: both updates apply, ``get_update()`` panics."""
    doc: Doc[Any] = Doc()
    doc.apply_update(one(ITEM, 2**32 - 1))
    doc.apply_update(one(ITEM, 0))
    with pytest.raises(YrsPanicError), panics_raised():
        doc.get_update()
    with pytest.raises(KeyboardInterrupt), panics_raised():
        raise KeyboardInterrupt
    with pytest.raises(ValueError), panics_raised():
        raise ValueError
