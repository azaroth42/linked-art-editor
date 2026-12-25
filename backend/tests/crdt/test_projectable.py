"""``lae.crdt.projectable``: the check ``crdt-ws`` runs on a copy of the draft (issue #215)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pycrdt import Array, Doc, Map, XmlFragment

from lae.corpus import corpus_files, load_record
from lae.crdt.projectable import MAX_DOCUMENT_DEPTH, json_depth, refusal_reason
from lae.crdt.rooms import Snapshot
from lae.labels.derive import with_derived_label
from lae.projection import hydrate, project
from lae.projection.project import record_map
from lae.projection.rules import entry_key
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.crdt.helpers import apply_case, load_fuzz_fixture


@pytest.mark.parametrize("path", corpus_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_refusal_reason_accepts_every_corpus_record(path: Path) -> None:
    record = load_record(path)
    assert refusal_reason(hydrate(record), "en") is None


def base_doc() -> tuple[Doc[Any], Map[Any]]:
    doc: Doc[Any] = Doc()
    root = record_map(doc)
    root["type"] = "HumanMadeObject"
    return doc, root


def bad_entry_key(root: Map[Any]) -> None:
    root['["identified_by",'] = Map({"_order": 1.0, "type": "Name"})


def bad_entry_key_not_strings(root: Map[Any]) -> None:
    root['["identified_by",1]'] = Map({"_order": 1.0, "type": "Name"})


def entry_without_order(root: Map[Any]) -> None:
    root[entry_key("identified_by", "a")] = Map({"type": "Name"})


def string_order(root: Map[Any]) -> None:
    root[entry_key("identified_by", "a")] = Map({"_order": "1", "type": "Name"})


def entry_not_a_map(root: Map[Any]) -> None:
    root[entry_key("identified_by", "a")] = "a string"


def under_property(value: Callable[[], Any]) -> Callable[[Map[Any]], None]:
    def edit(root: Map[Any]) -> None:
        root["dimension"] = value()

    return edit


@pytest.mark.parametrize(
    "edit",
    [
        bad_entry_key,
        bad_entry_key_not_strings,
        entry_without_order,
        string_order,
        entry_not_a_map,
        under_property(lambda: [1, 2]),
        under_property(lambda: {"a": 1}),
        under_property(lambda: {"_json": "{"}),
        under_property(lambda: float("nan")),
        under_property(lambda: float("inf")),
        under_property(lambda: b"bytes"),
        under_property(lambda: Array([1])),
        under_property(lambda: XmlFragment()),
    ],
    ids=[
        "entry-key-not-json",
        "entry-key-not-strings",
        "entry-without-order",
        "string-order",
        "entry-not-a-map",
        "plain-list",
        "plain-dict",
        "malformed-json",
        "nan",
        "infinity",
        "bytes",
        "array",
        "xml-fragment",
    ],
)
def test_refusal_reason_names_the_projection_code(edit: Callable[[Map[Any]], None]) -> None:
    doc, root = base_doc()
    assert refusal_reason(doc, "en") is None
    edit(root)
    assert refusal_reason(doc, "en") == "LAE-PROJ-005"


def nested(levels: int) -> Doc[Any]:
    """A document whose JSON-LD nests ``levels`` levels (the root object is level 1)."""
    doc, node = base_doc()
    for _ in range(levels - 1):
        node["part"] = Map()
        node = node["part"]
    return doc


def test_refusal_reason_bounds_the_depth() -> None:
    limit = sys.getrecursionlimit()
    deepest = nested(MAX_DOCUMENT_DEPTH)
    assert refusal_reason(deepest, "en") is None
    jsonld = with_derived_label(project(deepest), "en", NOTHING_KNOWN)
    assert json_depth(jsonld) == MAX_DOCUMENT_DEPTH
    snapshot = Snapshot(
        record_id=uuid4(),
        jsonld=jsonld,
        contributors=[],
        draft_epoch=0,
        base_version=1,
        last_update_id=0,
    )
    # crdt-ws sends it (model_dump_json) and the api reads it (CrdtWsClient.snapshot).
    assert Snapshot.model_validate_json(snapshot.model_dump_json()) == snapshot

    assert refusal_reason(nested(MAX_DOCUMENT_DEPTH + 1), "en") == "too-deep"
    very_deep = nested(600)
    with pytest.raises(RecursionError):
        project(very_deep)
    assert refusal_reason(very_deep, "en") == "too-deep"
    assert sys.getrecursionlimit() == limit


def test_refusal_reason_fails_closed_on_anything_else(monkeypatch: pytest.MonkeyPatch) -> None:
    from lae.crdt import projectable

    def explode(doc: Doc[Any], language: str) -> dict[str, Any]:
        raise TypeError("unexpected")

    monkeypatch.setattr(projectable, "draft_jsonld", explode)
    assert refusal_reason(nested(2), "en") == "projection-failed"


def test_refusal_reason_and_snapshot_agree() -> None:
    fixture = load_fuzz_fixture()
    for case in fixture["cases"]:
        doc, _applied = apply_case(fixture["base"], case["update"])
        try:
            jsonld = with_derived_label(project(doc), "en", NOTHING_KNOWN)
        except Exception:
            snapshots = False
        else:
            snapshots = json_depth(jsonld) <= MAX_DOCUMENT_DEPTH
        assert (refusal_reason(doc, "en") is None) == snapshots, case


def test_json_depth_is_iterative() -> None:
    deep: Any = 1
    for _ in range(10_000):
        deep = [deep]
    assert json_depth(deep) == 10_000
    assert [json_depth(scalar) for scalar in (None, 1, 1.5, "s", True)] == [0, 0, 0, 0, 0]
    assert json_depth({}) == 1
    assert json_depth([]) == 1
    assert json_depth([[1]]) == 2
    assert json_depth({"a": [1, {"b": {}}], "c": "d"}) == 4
