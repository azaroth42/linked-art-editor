"""``lae.curation.clone``: what a clone starts with (Phase 2 Step 2.10)."""

from __future__ import annotations

import copy
import json
from typing import Any

from uuid_utils.compat import uuid7

from lae.corpus import CORPUS_DIR, load_record
from lae.curation.clone import clone_content, clone_minter, is_unique_identifier
from lae.ids import NODE_PATH, record_uri
from lae.projection import assign_node_iris
from lae.vocab.equivalents import NOTHING_KNOWN, concept_key

BASE = "https://data.test/id/"
AAT = "http://vocab.getty.edu/aat/"
ACCESSION = f"{AAT}300312355"
SYSTEM_NUMBER = f"{AAT}300435704"
LOCAL_NUMBER = f"{AAT}300404621"
UNIQUE = frozenset({ACCESSION, SYSTEM_NUMBER})
KEYS = frozenset(map(concept_key, UNIQUE))
LUX_ACCESSION = "https://lux.collections.yale.edu/data/concept/3d9696be-0b9a-4a3d-b380-7584fbf96ac7"


def identifier(content: str, type_uri: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": "Identifier",
        "content": content,
        "classified_as": [{"id": type_uri, "type": "Type", **extra}],
    }


def source_record() -> tuple[dict[str, Any], str]:
    uri = record_uri(uuid7(), base_uri=BASE)
    data = {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": uri,
        "type": "HumanMadeObject",
        "_label": "The Harbour",
        "identified_by": [
            {"type": "Name", "content": "The Harbour"},
            identifier("1961.18.34", ACCESSION),
            identifier("12507", SYSTEM_NUMBER),
            identifier("A-7", LOCAL_NUMBER),
            # LUX classifies with its own concept, equivalent to the AAT one.
            identifier(
                "1961.18.35",
                LUX_ACCESSION,
                equivalent=[{"id": ACCESSION, "type": "Type", "_label": "Accession Number"}],
            ),
        ],
        "part": [
            {
                "type": "HumanMadeObject",
                "identified_by": [identifier("1961.18.34.a", ACCESSION), {"type": "Name"}],
            }
        ],
        "equivalent": [{"id": "https://elsewhere.example/thing/1", "type": "HumanMadeObject"}],
        "member_of": [{"id": record_uri(uuid7(), base_uri=BASE), "type": "Set"}],
    }
    data = assign_node_iris(data, uri)
    # One node refers to another node of the same record.
    data["part"][0]["part_of"] = [{"id": data["identified_by"][0]["id"], "type": "Name"}]
    return data, uri


def node_iris(value: Any) -> set[str]:
    text = json.dumps(value)
    return {
        token.strip('"')
        for token in text.replace(",", " ").replace("}", " ").replace("]", " ").split()
        if NODE_PATH in token
    }


def test_a_clone_shares_no_node_iri_and_keeps_no_unique_identifier() -> None:
    data, uri = source_record()
    before = copy.deepcopy(data)
    clone_uri = record_uri(uuid7(), base_uri=BASE)
    content = clone_content(data, uri, UNIQUE, NOTHING_KNOWN, clone_minter(clone_uri))
    assert data == before  # the source is not changed

    assert set(content) == {"_label", "identified_by", "part", "member_of"}
    source_nodes, clone_nodes = node_iris(data), node_iris(content)
    assert source_nodes and clone_nodes
    assert not source_nodes & clone_nodes
    assert all(iri.startswith(clone_uri + NODE_PATH) for iri in clone_nodes)

    contents = [entry.get("content") for entry in content["identified_by"]]
    assert contents == ["The Harbour", "A-7"]
    assert [entry.get("content") for entry in content["part"][0]["identified_by"]] == [None]
    # A reference to a node of the record follows the node to its new IRI.
    assert content["part"][0]["part_of"][0]["id"] == content["identified_by"][0]["id"]
    assert content["member_of"] == data["member_of"]


def test_every_node_gets_its_own_new_iri() -> None:
    data, uri = source_record()
    content = clone_content(
        data, uri, UNIQUE, NOTHING_KNOWN, clone_minter(record_uri(uuid7(), base_uri=BASE))
    )
    ids = [entry["id"] for entry in content["identified_by"]]
    assert len(set(ids)) == len(ids)


def test_without_unique_types_every_identifier_is_kept() -> None:
    data, uri = source_record()
    content = clone_content(
        data, uri, (), NOTHING_KNOWN, clone_minter(record_uri(uuid7(), base_uri=BASE))
    )
    assert len(content["identified_by"]) == len(data["identified_by"])


def test_is_unique_identifier() -> None:
    assert is_unique_identifier(identifier("1", ACCESSION), KEYS, NOTHING_KNOWN)
    assert not is_unique_identifier(identifier("1", LOCAL_NUMBER), KEYS, NOTHING_KNOWN)
    assert not is_unique_identifier(
        {**identifier("1", ACCESSION), "type": "Name"}, KEYS, NOTHING_KNOWN
    )
    single = {"type": "Identifier", "classified_as": {"id": ACCESSION, "type": "Type"}}
    assert is_unique_identifier(single, KEYS, NOTHING_KNOWN)
    assert not is_unique_identifier({"type": "Identifier", "content": "1"}, KEYS, NOTHING_KNOWN)
    assert not is_unique_identifier("text", KEYS, NOTHING_KNOWN)
    assert not is_unique_identifier(identifier("1", ACCESSION), frozenset(), NOTHING_KNOWN)


def test_a_lux_record_loses_its_accession_and_system_numbers() -> None:
    """The LUX object of the corpus: its accession and system numbers are LUX concepts that are
    ``equivalent`` to the AAT types; its other identifiers stay."""
    data = load_record(CORPUS_DIR / "lux/object-6a76f826-54e7-4b94-8fee-f043b29bb2b8.json")
    uri = data["id"]
    content = clone_content(
        data, uri, UNIQUE, NOTHING_KNOWN, clone_minter(record_uri(uuid7(), base_uri=BASE))
    )
    kept = [e["content"] for e in content["identified_by"] if e["type"] == "Identifier"]
    assert kept == ["F463", "JH1575"]
    assert "equivalent" not in content
