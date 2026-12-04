"""The GeoNames adapter: dump rows → Linked Art places with BCP 47 names (fixture files)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from lae.sidecar.build import BuiltEntity, build_entity
from lae.sidecar.datasets import version_graph
from lae.sidecar.sources.geonames import (
    NAMESPACE,
    export_jsonl,
    language_ref,
    place_record,
    read_places,
)

AMSTERDAM = "2759794"
NETHERLANDS = "2750405"


def row(geonameid: str, name: str, lat: str, lon: str, alternates: str = "") -> str:
    cells = [geonameid, name, name, alternates, lat, lon, "P", "PPLC", "NL", "", "07"]
    cells += ["0363", "", "", "741636", "", "13", "Europe/Amsterdam", "2024-01-01"]
    return "\t".join(cells) + "\n"


def alternate(n: int, geonameid: str, language: str, name: str, *flags: str) -> str:
    preferred, short, colloquial, historic = (*flags, "", "", "", "")[:4]
    cells = [str(n), geonameid, language, name, preferred, short, colloquial, historic, "", ""]
    return "\t".join(cells) + "\n"


def fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    places = tmp_path / "NL.txt"
    places.write_text(
        "# comment\n"
        + row(AMSTERDAM, "Amsterdam", "52.37403", "4.88969", "Amsterdam,Amsterdão")
        + row(NETHERLANDS, "Netherlands", "52.25", "5.75")
        + "short\trow\n"
    )
    names = tmp_path / "alternateNamesV2.txt"
    names.write_text(
        alternate(1, AMSTERDAM, "nl", "Amsterdam", "1")
        + alternate(2, AMSTERDAM, "fr", "Amsterdam")
        + alternate(3, AMSTERDAM, "pt", "Amsterdão")
        + alternate(4, AMSTERDAM, "link", "https://en.wikipedia.org/wiki/Amsterdam")
        + alternate(5, AMSTERDAM, "wkdt", "Q727")
        + alternate(6, AMSTERDAM, "en", "Mokum", "", "", "1")
        + alternate(7, AMSTERDAM, "nl", "Amstelredam", "", "", "", "1")
        + alternate(8, AMSTERDAM, "post", "1012")
        + alternate(9, AMSTERDAM, "fr_1793", "Amsterdam-la-Révolution")
        + alternate(10, "999", "en", "Elsewhere")
    )
    hierarchy = tmp_path / "hierarchy.txt"
    hierarchy.write_text(f"{NETHERLANDS}\t{AMSTERDAM}\tADM\n6255148\t{NETHERLANDS}\tADM\n")
    return places, names, hierarchy


def test_rows_become_places_with_language_tagged_names(tmp_path: Path) -> None:
    places, names, hierarchy = fixtures(tmp_path)
    out = tmp_path / "out" / "geonames.jsonl"
    summary = export_jsonl(places, out, alternate_names=names, hierarchy=hierarchy)
    assert (summary["written"], summary["with_alternate_names"], summary["with_parent"]) == (
        2,
        1,
        2,
    )
    amsterdam, netherlands = (json.loads(line) for line in out.read_text().splitlines())
    assert amsterdam["id"] == f"{NAMESPACE}{AMSTERDAM}"
    assert amsterdam["defined_by"] == "POINT(4.88969 52.37403)"
    assert amsterdam["part_of"] == [{"id": f"{NAMESPACE}{NETHERLANDS}", "type": "Place"}]
    assert amsterdam["equivalent"] == [
        {"id": "http://www.wikidata.org/entity/Q727", "type": "Place"}
    ]
    named = [
        (name["content"], [lang["notation"] for lang in name.get("language", [])])
        for name in amsterdam["identified_by"]
    ]
    # Colloquial, historic, link and postal entries are not names; fr_1793 has no language.
    assert named == [
        ("Amsterdam", []),
        ("Amsterdam", ["nl"]),
        ("Amsterdam", ["fr"]),
        ("Amsterdão", ["pt"]),
        ("Amsterdam-la-Révolution", []),
    ]
    assert netherlands["identified_by"] == [
        {
            "type": "Name",
            "content": "Netherlands",
            "classified_as": [amsterdam["identified_by"][0]["classified_as"][0]],
        }
    ]


def test_without_alternate_names_the_column_gives_untagged_names(tmp_path: Path) -> None:
    places, _, _ = fixtures(tmp_path)
    first = next(read_places(places))
    record = place_record(first, None, None)
    assert [name["content"] for name in record["identified_by"]] == ["Amsterdam", "Amsterdão"]
    assert "part_of" not in record and "language" not in record["identified_by"][1]


def test_a_zipped_country_file_is_read(tmp_path: Path) -> None:
    places, _, _ = fixtures(tmp_path)
    archive = tmp_path / "NL.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(places, "NL.txt")
        handle.writestr("readme.txt", "GeoNames")
    assert [place["geonameid"] for place in read_places(archive)] == [AMSTERDAM, NETHERLANDS]


def test_language_references_use_the_aat_when_it_has_the_language() -> None:
    assert language_ref("en")["id"] == "http://vocab.getty.edu/aat/300388277"
    assert language_ref("zu") == {
        "id": "http://vocab.getty.edu/language/zu",
        "type": "Language",
        "_label": "zu",
        "notation": "zu",
    }


def test_a_converted_place_builds_with_its_labels_and_geometry(tmp_path: Path) -> None:
    places, names, hierarchy = fixtures(tmp_path)
    out = tmp_path / "geonames.jsonl"
    export_jsonl(places, out, alternate_names=names, hierarchy=hierarchy, limit=1)
    record = json.loads(out.read_text().splitlines()[0])
    graph = version_graph("geonames", "t")
    built = build_entity(
        record, dataset_id="geonames", graph=graph, context_version=1, label_language="en"
    )
    assert isinstance(built, BuiltEntity)
    labels = json.loads(built.labels)
    assert labels["nl"] == "Amsterdam" and labels["pt"] == "Amsterdão"
    assert built.default_label == "Amsterdam"
    assert "POINT(4.88969 52.37403)" in built.nquads
