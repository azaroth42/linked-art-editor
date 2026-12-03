"""The change a batch makes to one record's data: find and replace a reference (Step 2.8).

A pure function, ``apply_operation``, with no I/O. The operation is stored in the batch's
manifest when it is staged and applied again, to the exact version it was staged against, when
the batch is committed.

**What is found.** A *reference* is any object below the root, outside ``@context``, with a
string ``id`` (``lae.labels.refs``, the definition merge and publish use). A reference matches
when its ``id`` is one of ``old_uris`` and, if the operation has a ``path``, when the property
names on the way to it are exactly ``path`` (``classified_as`` matches ``/classified_as/0`` but
not ``/identified_by/0/classified_as/0``; ``produced_by.carried_out_by`` matches
``/produced_by/carried_out_by/1``). Without a ``path`` every matching reference is found, at any
depth.

**What is replaced.** A matching reference keeps every key it has except ``id`` (the new URI),
``_label`` (the new label, or none: publish transcludes labels of known entities on read) and,
when the new reference names one, ``type``. If the list it is in already holds a reference to
the new URI, the matching reference is removed instead, so a list never names the new URI
twice; two matching references in one list become one.

**Adding** (``add_missing``, fill-down): when, after the replacement, the property ``path`` (a
single top-level property) holds no reference to the new URI, the new reference is appended to
it (the property becomes a list if it was a single object, and is created if absent).

The answer is the new data and the JSON Pointers (RFC 6901) of what changed, in document order:
the matching references in the data as it was, then ``/<path>/-`` for an append. No pointer
means nothing changed.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from lae.labels.refs import CONTEXT_KEY, is_labelled_reference


class NewReference(BaseModel):
    """The reference a batch puts in place: its URI and, optionally, its class and label."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    id: str
    type: str | None = None
    label: str | None = None
    """Written as ``_label`` (kept only while the URI has no ``entity_labels`` row)."""

    def as_reference(self) -> dict[str, Any]:
        """The JSON-LD object of the reference."""
        found: dict[str, Any] = {"id": self.id}
        if self.type is not None:
            found["type"] = self.type
        if self.label is not None:
            found["_label"] = self.label
        return found


class Operation(BaseModel):
    """A find-and-replace of references (module docstring)."""

    model_config = ConfigDict(frozen=True)

    path: str | None
    """Property names joined by ``.``; ``None``: anywhere."""
    old_uris: tuple[str, ...]
    new: NewReference
    add_missing: bool = False


@dataclass(frozen=True, slots=True)
class _Found:
    container: dict[str, Any] | list[Any]
    key: str | int
    pointer: str


def _token(key: str | int) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def property_path(pointer: str) -> str:
    """The property names of a JSON Pointer, joined by ``.`` (list indexes left out)."""
    names = [
        token.replace("~1", "/").replace("~0", "~")
        for token in pointer.split("/")[1:]
        if not token.isdigit()
    ]
    return ".".join(names)


def _walk(
    value: Any, container: dict[str, Any] | list[Any], key: str | int, pointer: str
) -> Iterator[_Found]:
    if isinstance(value, dict):
        if is_labelled_reference(value):
            yield _Found(container, key, pointer)
        for child_key, child in value.items():
            if child_key != CONTEXT_KEY:
                yield from _walk(child, value, child_key, f"{pointer}/{_token(child_key)}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, value, index, f"{pointer}/{index}")


def _references(data: dict[str, Any]) -> Iterator[_Found]:
    """Every reference below the root of ``data``, in document order (outer first)."""
    for key, value in data.items():
        if key != CONTEXT_KEY:
            yield from _walk(value, data, key, f"/{_token(key)}")


def _cites(value: Any, uri: str) -> bool:
    items = value if isinstance(value, list) else [value]
    return any(isinstance(item, dict) and item.get("id") == uri for item in items)


def _replaced(reference: Mapping[str, Any], new: NewReference) -> dict[str, Any]:
    result = {key: value for key, value in reference.items() if key != "_label"}
    result["id"] = new.id
    if new.type is not None:
        result["type"] = new.type
    if new.label is not None:
        result["_label"] = new.label
    return result


def apply_operation(
    data: Mapping[str, Any], operation: Operation
) -> tuple[dict[str, Any], list[str]]:
    """Return ``data`` changed by ``operation`` and the pointers of the change (module docstring).

    ``data`` is not modified.
    """
    result = copy.deepcopy(dict(data))
    wanted = set(operation.old_uris)
    found = [
        item
        for item in _references(result)
        if item.container[item.key]["id"] in wanted  # type: ignore[index]
        and (operation.path is None or property_path(item.pointer) == operation.path)
    ]
    pointers = [item.pointer for item in found]
    new_id = operation.new.id
    # Lists first gather what goes; removing by index from the end keeps earlier indexes valid.
    drop: dict[int, tuple[list[Any], set[int]]] = {}
    for item in found:
        if isinstance(item.container, list):
            assert isinstance(item.key, int)
            entry = drop.setdefault(id(item.container), (item.container, set()))
            entry[1].add(item.key)
        else:
            current = item.container[item.key]  # type: ignore[index]
            item.container[item.key] = _replaced(current, operation.new)  # type: ignore[index]
    for container, indexes in drop.values():
        others_cite = any(
            isinstance(entry, dict) and entry.get("id") == new_id
            for index, entry in enumerate(container)
            if index not in indexes
        )
        keep = None if others_cite else min(indexes)
        for index in sorted(indexes, reverse=True):
            if index == keep:
                container[index] = _replaced(container[index], operation.new)
            else:
                del container[index]
    if operation.add_missing and operation.path is not None:
        present = result.get(operation.path)
        if not _cites(present, new_id):
            reference = operation.new.as_reference()
            if present is None:
                result[operation.path] = [reference]
            elif isinstance(present, list):
                present.append(reference)
            else:
                result[operation.path] = [present, reference]
            pointers.append(f"/{_token(operation.path)}/-")
    return result, pointers
