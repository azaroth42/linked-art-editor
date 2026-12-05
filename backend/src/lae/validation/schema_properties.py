"""The properties the vendored JSON Schema allows on each class.

They are the fixed list an ``AttributeAssignment``'s ``assigned_property`` is chosen from (owner
decision A3 on epic #197, 2026-12-02: "a fixed list, the properties in the schema"): an
assignment on a node of class ``C`` assigns one of the properties a ``C`` may have. The classes
and their properties are those of ``lae.validation.shapegen.SchemaModel`` (every definition of a
class in every file, merged), without the keys that are not properties (``@context``, ``id``,
``type``, ``_label``).

The editor reads the list from ``frontend/src/widgets/schemaProperties.json``, which
``scripts/generate_schema_properties.py`` writes from this module; ``--check`` (and
``tests/validation/test_schema_properties.py``) fail when the file is stale.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from lae.validation.shapegen import SchemaModel

FRONTEND_FILE: Final = Path("frontend/src/widgets/schemaProperties.json")
"""Where the editor's copy is, relative to the repository root."""


def schema_properties(model: SchemaModel | None = None) -> dict[str, list[str]]:
    """Every class of the schema with the sorted names of the properties it may have."""
    schema = model or SchemaModel()
    return {
        name: sorted(schema.classes[name].occurrences)
        for name in sorted(schema.classes)
        if schema.classes[name].occurrences
    }


def schema_properties_json(model: SchemaModel | None = None) -> str:
    """The editor's copy: :func:`schema_properties` as JSON, one class per line."""
    properties = schema_properties(model)
    lines = [f"  {json.dumps(name)}: {json.dumps(names)}" for name, names in properties.items()]
    return "{\n" + ",\n".join(lines) + "\n}\n"
