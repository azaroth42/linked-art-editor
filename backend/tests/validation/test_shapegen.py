"""The shape generator (``lae.validation.shapegen``, issue #217, ADR-0053)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from functools import cache
from pathlib import Path

import pytest

from lae.validation import shapegen
from lae.validation.schema_map import SCHEMA_BY_TYPE
from lae.validation.shapegen import (
    Analysis,
    GenerationError,
    Ledger,
    Ontology,
    SchemaModel,
    Shape,
    analyse,
    build_shapes,
    generate,
    stale_files,
    write_files,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CRM = "http://www.cidoc-crm.org/cidoc-crm/"


@cache
def analysis() -> Analysis:
    return analyse(SchemaModel(), Ontology())


@cache
def shapes() -> tuple[Shape, ...]:
    return tuple(build_shapes(analysis(), Ledger.load(shapegen.SOURCE_DIR / "codes.json")))


def constraints(class_name: str, key: str) -> dict[str, tuple[str, ...]]:
    rule = next(r for r in analysis().rules[class_name] if r.key == key)
    return {kind: c.classes for kind, c in rule.constraints.items()}


def test_the_committed_files_are_what_the_inputs_generate() -> None:
    """Edit profiles/schema, profiles/ontology or profiles/shapes/source, then run
    ``uv run --project backend python scripts/generate_shapes.py``."""
    assert stale_files(generate(), REPO_ROOT) == []


def test_the_vendored_ontology_is_the_one_source_md_records() -> None:
    """``profiles/ontology/SOURCE.md`` gives the sha256 of each vendored file: a change to one
    without re-vendoring (and regenerating) fails here."""
    source = (shapegen.ONTOLOGY_DIR / "SOURCE.md").read_text(encoding="utf-8")
    recorded = dict(re.findall(r"^\| `([^`]+)` \| `([0-9a-f]{64})` \|$", source, re.MULTILINE))
    assert set(recorded) == {"crm_vocab.tsv", "crm-profile.json"}
    for name, digest in recorded.items():
        data = (shapegen.ONTOLOGY_DIR / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, name


def test_every_record_class_and_nested_node_has_a_file() -> None:
    files = generate()
    for name in [*SCHEMA_BY_TYPE, "Name", "Identifier", "LinguisticObject", "Dimension"]:
        assert f"profiles/shapes/{name}.ttl" in files
    for name in ["TimeSpan", "AttributeAssignment", "Production", "MonetaryAmount", "Right"]:
        assert f"profiles/shapes/{name}.ttl" in files
    assert {"profiles/shapes/common.ttl", "profiles/shapes/shared.ttl"} <= set(files)


def test_definitions_of_a_class_are_merged() -> None:
    # Every Name definition requires one content; a LinguisticObject requires one only as a
    # Statement, not as a record or an embedded web page.
    assert constraints("Name", "content") == {"maxCount": (), "minCount": ()}
    assert constraints("LinguisticObject", "content") == {"maxCount": ()}
    assert constraints("HumanMadeObject", "made_of") == {"class": ("Material",)}
    assert constraints("Production", "carried_out_by") == {"class": ("Group", "Person")}
    assert constraints("Dimension", "value") == {"maxCount": (), "minCount": (), "datatype": ()}
    assert analysis().models["HumanMadeObject"].record
    assert not analysis().models["Production"].record


def test_a_record_class_accepts_its_own_class_in_equivalent() -> None:
    """ADR-0030 §6: event.json allows only Activity there, also for Event and Period records."""
    assert constraints("Period", "equivalent")["class"] == ("Activity", "Period")
    assert constraints("Activity", "equivalent")["class"] == ("Activity",)


def test_no_constraint_on_date_time_strings() -> None:
    """README rule 8: rdflib cannot hold BCE dates, so SHACL never touches them."""
    assert constraints("TimeSpan", "begin_of_the_begin") == {}
    assert constraints("TimeSpan", "end_of_the_end") == {}


def test_the_ontology_adds_warnings_only_where_it_is_stricter() -> None:
    # The schema leaves establishes open (an unresolvable $ref); the range is crm:E30_Right.
    assert constraints("RightAcquisition", "establishes")["ontologyClass"] == ("Right",)
    # The schema allows a list; the Linked Art profile one value.
    assert "ontologyMaxCount" in constraints("HumanMadeObject", "current_permanent_custodian")
    assert all(
        kind not in constraints("HumanMadeObject", "made_of")
        for kind in ("ontologyClass", "ontologyMaxCount")
    )


def test_a_class_constraint_that_allows_every_record_class_is_not_generated() -> None:
    assert constraints("LinguisticObject", "about")["class"] == tuple(sorted(SCHEMA_BY_TYPE))
    assert not [s for s in shapes() if "about" in s.keys and s.constraints[0].kind == "class"]


def test_a_shared_constraint_is_one_shape() -> None:
    classified = [s for s in shapes() if s.predicate == CRM + "P2_has_type"]
    assert len(classified) == 1
    (shape,) = classified
    assert shape.subjects_of and shape.code == "LAE-SHACL-022"
    assert shape.params == {"property": "classified_as", "expected": ["Type"]}
    # The parts of an activity differ by class (a Production's are Productions, a provenance
    # Activity's are its transfers), so each set of classes is a shape of the classes that have it.
    parts = [s for s in shapes() if s.predicate == CRM + "P9_consists_of" and "class" in s.name]
    assert len(parts) > 1 and all(not s.subjects_of and s.target_classes for s in parts)
    assert ("Production",) in {s.constraints[0].classes for s in parts}


def test_codes_of_their_own_keep_their_meaning() -> None:
    by_code = {s.code: s for s in shapes() if s.params is None}
    assert set(by_code) == {
        f"LAE-SHACL-{n:03d}" for n in (4, 5, 6, 7, 8, 11, 12, 13, 16, 17, 19, 21)
    }
    assert by_code["LAE-SHACL-006"].target_classes == ("HumanMadeObject",)
    assert by_code["LAE-SHACL-008"].severity == "warning"
    assert set(by_code["LAE-SHACL-021"].target_classes) == {
        "Currency",
        "Language",
        "Material",
        "MeasurementUnit",
        "Type",
    }
    # The generic shapes leave out what a code of its own covers.
    assert not [
        s
        for s in shapes()
        if s.params is not None and s.predicate == CRM + "P45_consists_of" and "class" in s.name
    ]


def test_the_upstream_report_lists_the_disagreements() -> None:
    report = generate()[shapegen.REPORT_PATH]
    assert "`core.json#/$defs/LegalRight`" in report
    assert "| `Encounter` | `part_of` |" in report  # the context has no part_of on Encounter
    assert "| `Period` | `carried_out_by` | `P14_carried_out_by` has the domain" in report


def _sources(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    shutil.copytree(shapegen.SOURCE_DIR, source)
    return source


def _edit_ledger(source: Path, change: dict[str, object]) -> None:
    path = source / "codes.json"
    data = json.loads(path.read_text())
    data.update(change)
    path.write_text(json.dumps(data))


def test_a_code_of_its_own_must_match_the_constraints(tmp_path: Path) -> None:
    source = _sources(tmp_path)
    data = json.loads((source / "codes.json").read_text())
    data["own"][2]["kinds"] = ["class", "maxCount"]  # made_of is a list
    _edit_ledger(source, {"own": data["own"]})
    with pytest.raises(GenerationError, match="LAE-SHACL-006"):
        generate(source_dir=source)


def test_the_ledger_never_reuses_a_code(tmp_path: Path) -> None:
    source = _sources(tmp_path)
    data = json.loads((source / "codes.json").read_text())
    data["kinds"]["class"]["code"] = "LAE-SHACL-009"
    _edit_ledger(source, {"kinds": data["kinds"]})
    with pytest.raises(GenerationError, match="used twice, or a retired code"):
        generate(source_dir=source)
    _edit_ledger(
        source,
        {
            "next": "LAE-SHACL-027",
            "kinds": json.loads((shapegen.SOURCE_DIR / "codes.json").read_text())["kinds"],
        },
    )
    with pytest.raises(GenerationError, match="next"):
        generate(source_dir=source)


def test_the_recommendations_must_be_in_the_ledger(tmp_path: Path) -> None:
    source = _sources(tmp_path)
    text = (source / "Person.ttl").read_text().replace("LAE-SHACL-015", "LAE-SHACL-099")
    (source / "Person.ttl").write_text(text)
    with pytest.raises(GenerationError, match="recommendations"):
        generate(source_dir=source)


def test_writing_replaces_stale_files_and_keeps_generated_value_set_shapes(tmp_path: Path) -> None:
    files = {"profiles/shapes/A.ttl": "a\n", "docs/upstream/x.md": "x\n"}
    shapes_dir = tmp_path / "profiles" / "shapes"
    shapes_dir.mkdir(parents=True)
    (tmp_path / "docs" / "upstream").mkdir(parents=True)
    (shapes_dir / "Old.ttl").write_text("old\n")
    (shapes_dir / "_generated_vocab.ttl").write_text("vocab\n")
    assert sorted(stale_files(files, tmp_path)) == sorted([*files, "profiles/shapes/Old.ttl"])
    write_files(files, tmp_path)
    assert stale_files(files, tmp_path) == []
    assert not (shapes_dir / "Old.ttl").exists()
    assert (shapes_dir / "_generated_vocab.ttl").read_text() == "vocab\n"
