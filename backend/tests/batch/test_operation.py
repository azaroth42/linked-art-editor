"""``lae.batch.operation.apply_operation``: what a batch changes in one record (Step 2.8)."""

from __future__ import annotations

from typing import Any

from lae.batch.operation import NewReference, Operation, apply_operation, property_path

OLD = "http://vocab.getty.edu/aat/300033618"
NEW = "http://vocab.getty.edu/aat/300047090"
OTHER = "http://vocab.getty.edu/aat/300015045"


def record(**rest: Any) -> dict[str, Any]:
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": "https://data.test/id/1",
        "type": "HumanMadeObject",
        "_label": "A thing",
        **rest,
    }


def replace(path: str | None, *, label: str | None = None, kind: str | None = None) -> Operation:
    return Operation(path=path, old_uris=(OLD,), new=NewReference(id=NEW, type=kind, label=label))


def test_property_path_leaves_out_list_indexes() -> None:
    assert property_path("/classified_as/0") == "classified_as"
    assert property_path("/produced_by/carried_out_by/2") == "produced_by.carried_out_by"
    assert property_path("/a~1b/0") == "a/b"


def test_a_reference_at_the_path_gets_the_new_uri_and_loses_its_label() -> None:
    data = record(
        classified_as=[
            {"id": OLD, "type": "Type", "_label": "painting", "classified_as": [{"id": OTHER}]}
        ]
    )
    new, paths = apply_operation(data, replace("classified_as"))
    assert paths == ["/classified_as/0"]
    assert new["classified_as"] == [{"id": NEW, "type": "Type", "classified_as": [{"id": OTHER}]}]
    assert data["classified_as"][0]["id"] == OLD  # the input is not modified


def test_the_path_must_match_exactly() -> None:
    data = record(
        classified_as=[{"id": OTHER, "type": "Type"}],
        identified_by=[
            {"type": "Name", "content": "x", "classified_as": [{"id": OLD, "type": "Type"}]}
        ],
    )
    assert apply_operation(data, replace("classified_as")) == (data, [])
    new, paths = apply_operation(data, replace("identified_by.classified_as"))
    assert paths == ["/identified_by/0/classified_as/0"]
    assert new["identified_by"][0]["classified_as"][0]["id"] == NEW


def test_without_a_path_every_reference_is_replaced_in_document_order() -> None:
    data = record(
        classified_as=[{"id": OLD, "type": "Type"}],
        produced_by={"type": "Production", "technique": [{"id": OLD, "type": "Type"}]},
    )
    new, paths = apply_operation(data, replace(None, label="Oil", kind="Type"))
    assert paths == ["/classified_as/0", "/produced_by/technique/0"]
    assert new["classified_as"] == [{"id": NEW, "type": "Type", "_label": "Oil"}]
    assert new["produced_by"]["technique"] == [{"id": NEW, "type": "Type", "_label": "Oil"}]


def test_a_list_never_names_the_new_uri_twice() -> None:
    data = record(
        classified_as=[
            {"id": OLD, "type": "Type"},
            {"id": OTHER, "type": "Type"},
            {"id": NEW, "type": "Type"},
        ]
    )
    new, paths = apply_operation(data, replace("classified_as"))
    assert paths == ["/classified_as/0"]
    assert new["classified_as"] == [{"id": OTHER, "type": "Type"}, {"id": NEW, "type": "Type"}]


def test_a_single_object_is_replaced_in_place() -> None:
    data = record(produced_by={"type": "Production", "carried_out_by": {"id": OLD}})
    new, paths = apply_operation(data, replace("produced_by.carried_out_by"))
    assert paths == ["/produced_by/carried_out_by"]
    assert new["produced_by"]["carried_out_by"] == {"id": NEW}


def test_fill_down_replaces_what_the_column_showed_or_appends() -> None:
    fill = Operation(
        path="classified_as",
        old_uris=(OLD,),
        new=NewReference(id=NEW, type="Type", label="Sculpture"),
        add_missing=True,
    )
    shown = record(classified_as=[{"id": OTHER, "type": "Type"}, {"id": OLD, "type": "Type"}])
    new, paths = apply_operation(shown, fill)
    assert paths == ["/classified_as/1"]
    assert new["classified_as"][1] == {"id": NEW, "type": "Type", "_label": "Sculpture"}

    new, paths = apply_operation(record(), fill)
    assert paths == ["/classified_as/-"]
    assert new["classified_as"] == [{"id": NEW, "type": "Type", "_label": "Sculpture"}]

    already = record(classified_as=[{"id": NEW, "type": "Type"}])
    assert apply_operation(already, fill) == (already, [])
