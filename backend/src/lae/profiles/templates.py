"""Starter templates: ``profiles/templates/<class>-<slug>.json`` (Phase 2 Step 2.10; spec §6).

A starter template is the content a new record (or a few linked new records) starts with, for
repetitive cataloguing. ``GET /api/templates?class=`` lists them and
``POST /api/records/from-template/{name}`` creates their records through the ordinary creation
path (``lae.api.records.create_draft_record``), each a never-published record with a draft. The
format of a file (``profiles/README.md``, "Starter templates"):

- the **name** is the file name without ``.json``: ``<class>-<slug>``, where ``<class>`` is a
  record class (``RECORD_TYPES``) and ``<slug>`` lower-case words joined by hyphens;
- ``label`` and ``description``: language maps (``en`` required) for the "New record" dialog;
- ``records``: the records it creates, in order, each a JSON-LD object with a ``type`` and no
  ``id``, ``@context`` or internal node IRIs. The **last** one is the record the editor opens
  and its ``type`` is ``<class>``. The others are created first; a record refers to another one
  with ``{"id": "lae-template:<n>", "type": ...}`` (``n`` its index in ``records``), which
  becomes that record's new URI. Since the opened record refers to them, they are its dependent
  stubs and are published with it in one bundle (Step 1.10);
- a ``Name`` at the root of a record's ``identified_by`` with ``"content": ""`` is a title to
  fill in. When the request gives a ``title`` it is written into every such name, of every
  record (a composite's second record has no form to fill it in; the editor fills in the rest).
  Other empty values (an identifier's ``content``, a dimension's missing ``value``) are left for
  the cataloguer and shown by validation until they are entered.

``load_templates`` reads and checks the directory once per process; the API loads it at start
(``warm_up``), so a broken file stops the start. ``TemplateConfigError`` lists every problem.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

from lae.ids import new_uuid7
from lae.projection import ProjectionError, hydrate

TEMPLATES_DIR: Final = Path(__file__).resolve().parents[4] / "profiles" / "templates"
TEMPLATE_SUFFIX: Final = ".json"
REFERENCE_PREFIX: Final = "lae-template:"
"""``id`` of a reference to another record of the same template: ``lae-template:<index>``."""

_NAME = re.compile(r"^(?P<cls>[A-Z][A-Za-z]+)-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)$")
_REFERENCE = re.compile(rf"^{re.escape(REFERENCE_PREFIX)}(?P<index>0|[1-9][0-9]*)$")
_FORBIDDEN_KEYS: Final = frozenset({"@context", "id", "_label"})
_CHECK_BASE: Final = "https://template.invalid/"


class TemplateConfigError(RuntimeError):
    """``profiles/templates/`` has a bad file; the message lists every problem."""


@dataclass(frozen=True, slots=True)
class Template:
    """One starter template, as read from its file."""

    name: str
    record_class: str
    label: dict[str, str]
    description: dict[str, str] | None
    records: tuple[dict[str, Any], ...]

    @property
    def classes(self) -> list[str]:
        """The classes of the records it creates, in creation order (the last is opened)."""
        return [str(record["type"]) for record in self.records]


def instantiate(
    template: Template, uris: list[str], title: str | None = None
) -> list[dict[str, Any]]:
    """Return the content of each record of ``template``, the ``n``-th to be created at
    ``uris[n]``: references between them resolved, ``title`` written into empty names."""
    if len(uris) != len(template.records):
        raise ValueError(f"{template.name} creates {len(template.records)} records")
    out: list[dict[str, Any]] = []
    for record in template.records:
        content = _resolve(record, uris)
        if title:
            for name in _title_names(content):
                name["content"] = title
        out.append(content)
    return out


def _resolve(value: Any, uris: list[str]) -> Any:
    """A deep copy of ``value`` with every ``lae-template:<n>`` ``id`` replaced by ``uris[n]``."""
    if isinstance(value, list):
        return [_resolve(item, uris) for item in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, item in value.items():
        match = _REFERENCE.match(item) if key == "id" and isinstance(item, str) else None
        out[key] = uris[int(match["index"])] if match else _resolve(item, uris)
    return out


def _title_names(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The names of the root ``identified_by`` whose ``content`` is empty: titles to fill in."""
    names = record.get("identified_by")
    if not isinstance(names, list):
        return []
    return [
        name
        for name in names
        if isinstance(name, dict) and name.get("type") == "Name" and name.get("content") == ""
    ]


def _references(value: Any) -> list[str]:
    """Every ``id`` in ``value`` that starts with ``lae-template:``."""
    if isinstance(value, list):
        return [found for item in value for found in _references(item)]
    if not isinstance(value, dict):
        return []
    found: list[str] = []
    for key, item in value.items():
        if key == "id" and isinstance(item, str) and item.startswith(REFERENCE_PREFIX):
            found.append(item)
        else:
            found.extend(_references(item))
    return found


def _lang_map(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and "en" in value
        and all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in value.items())
    )


def _check(
    path: Path, data: Any, record_types: frozenset[str]
) -> tuple[Template | None, list[str]]:
    """Read one template file; return it and the problems found (``None`` if there are any)."""
    problems: list[str] = []
    where = path.name
    match = _NAME.match(path.stem)
    if match is None:
        return None, [f"{where}: the name must be <class>-<slug> (lower-case words, hyphens)"]
    record_class = match["cls"]
    if record_class not in record_types:
        problems.append(f"{where}: {record_class} is not a record class")
    if not isinstance(data, dict):
        return None, [*problems, f"{where}: a template is a JSON object"]
    unknown = sorted(set(data) - {"label", "description", "records"})
    if unknown:
        problems.append(f"{where}: unknown keys {unknown}")
    if not _lang_map(data.get("label")):
        problems.append(f"{where}: label must be a language map with an 'en' entry")
    description = data.get("description")
    if description is not None and not _lang_map(description):
        problems.append(f"{where}: description must be a language map with an 'en' entry")
    records = data.get("records")
    if not isinstance(records, list) or not records:
        return None, [*problems, f"{where}: records must be a non-empty list"]
    uris = [f"{_CHECK_BASE}{new_uuid7()}" for _ in records]
    for index, record in enumerate(records):
        problems.extend(
            _check_record(f"{where} records[{index}]", record, index, uris, record_types)
        )
    if isinstance(records[-1], dict) and records[-1].get("type") != record_class:
        problems.append(f"{where}: the last record must be a {record_class}, the name's class")
    if problems:
        return None, problems
    return (
        Template(
            name=path.stem,
            record_class=record_class,
            label=data["label"],
            description=description,
            records=tuple(records),
        ),
        [],
    )


def _check_record(
    at: str, record: Any, index: int, uris: list[str], record_types: frozenset[str]
) -> list[str]:
    """The problems of ``records[index]`` of a template (``uris``: one per record, to check)."""
    if not isinstance(record, dict) or record.get("type") not in record_types:
        return [f"{at}: a record with a type that is a record class"]
    problems: list[str] = []
    forbidden = sorted(_FORBIDDEN_KEYS & set(record))
    if forbidden:
        problems.append(f"{at}: may not have {forbidden}")
    for reference in _references(record):
        found = _REFERENCE.match(reference)
        target = int(found["index"]) if found else -1
        if not 0 <= target < len(uris) or target == index:
            problems.append(f"{at}: {reference} names no other record of the template")
    if problems:
        return problems
    try:
        hydrate({**_resolve(record, uris), "id": uris[index]}, uris[index])
    except ProjectionError as error:
        problems.append(f"{at}: cannot be a draft ({error.code})")
    return problems


@cache
def load_templates(templates_dir: Path = TEMPLATES_DIR) -> dict[str, Template]:
    """Read and check every ``*.json`` of ``templates_dir``; return them by name, sorted.

    Raises ``TemplateConfigError`` listing every problem. A missing directory has no templates.
    """
    # Imported here: lae.api.records imports lae.projection and much else besides.
    from lae.api.records import RECORD_TYPES

    templates: dict[str, Template] = {}
    problems: list[str] = []
    if not templates_dir.is_dir():
        return templates
    for path in sorted(templates_dir.glob(f"*{TEMPLATE_SUFFIX}")):
        try:
            data = json.loads(path.read_bytes())
        except (OSError, ValueError) as error:
            problems.append(f"{path.name}: not readable JSON ({error})")
            continue
        template, found = _check(path, data, RECORD_TYPES)
        problems.extend(found)
        if template is not None:
            templates[template.name] = template
    if problems:
        raise TemplateConfigError("\n".join(problems))
    return templates


def warm_up() -> None:
    """Load and check the templates now (the API lifespan calls it)."""
    load_templates()
