"""Labels of a record, by language, for ``entity_labels`` (Step 1.5; contract 1.19c §2.3).

The labels are the record's own ``identified_by`` ``Name`` entries: if any is a Primary Name
(``aat:300404670``) only the Primary Names, else all. A Name counts for each of its languages
(``lae.labels.langtags.language_tags``); one without a language is ``und``. For each language the
first in document order is used, so a caller that chooses from ``labels`` by language never sees a
name that is not primary in place of one that is. Autocomplete and search hold every name.

The default label is, in order: the content of ``primary_name`` (the first primary name in the
installation's label language, ``Settings.label_language``; else the first primary name; else the
first Name), the root ``_label``, the record ``id``. The language is a required argument: these
functions never read the settings (Step 1.19a; ``lae.labels.derive`` uses the same selection
for a record's derived root ``_label``).

So is ``known``, what the concept records here state in ``equivalent``: the type "preferred terms"
of this installation is Primary Name, and its language "English" is English
(``lae.vocab.recognised.load_recognised``; ``NOTHING_KNOWN`` for a caller that needs neither).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Final, NamedTuple

from lae.labels.langtags import language_tags, primary_language
from lae.vocab.equivalents import Equivalents, concept_key, stands_for

PRIMARY_NAME_AAT_ID: Final = "300404670"
"""AAT *preferred terms* (Linked Art's Primary Name), as the digits after ``aat/``."""

LABELS_VERSION: Final = 2
"""The rule by which stored labels are derived (contract 1.19c §2.3): change it with any change of
this module, ``lae.labels.langtags`` or ``lae.sidecar.build.sidecar_names`` that gives a record
other labels. ``lae.labels.state`` compares it with the version the stored rows were written by."""

_PRIMARY: Final = frozenset({concept_key(f"aat:{PRIMARY_NAME_AAT_ID}")})


class NameLabel(NamedTuple):
    """One usable ``Name`` of a record."""

    languages: tuple[str, ...]
    """Its BCP-47 tags, without repeats; ``("und",)`` if none is known."""
    content: str
    primary: bool


def _as_list(value: Any) -> list[Any]:
    """JSON-LD allows a single object where an array is usual; treat it as a one-item array."""
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def is_primary_name(name: Mapping[str, Any], known: Equivalents) -> bool:
    """True if ``name`` is classified as Primary Name (``aat:300404670``), by that address or by
    a concept that names it as ``equivalent``."""
    return any(
        isinstance(entry, Mapping) and stands_for(entry, _PRIMARY, known) is not None
        for entry in _as_list(name.get("classified_as"))
    )


def iter_name_nodes(jsonld: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Yield the record's ``Name`` entries that have non-blank string ``content``, in order."""
    for name in _as_list(jsonld.get("identified_by")):
        if not isinstance(name, Mapping) or name.get("type") != "Name":
            continue
        content = name.get("content")
        if isinstance(content, str) and content.strip():
            yield name


def iter_names(jsonld: Mapping[str, Any], known: Equivalents) -> Iterator[NameLabel]:
    """``iter_name_nodes``, read."""
    for name in iter_name_nodes(jsonld):
        yield NameLabel(language_tags(name, known), name["content"], is_primary_name(name, known))


def primary_name(names: Iterable[NameLabel], label_language: str) -> NameLabel | None:
    """The name a record is labelled by: the first primary name one of whose languages is
    ``label_language``, else the first primary name, else the first name, else ``None``.

    ``label_language`` is compared as given (a lower-case primary language subtag such as
    ``en``, as ``Settings.label_language`` holds it); another string matches no name.
    """
    found = list(names)
    primaries = [name for name in found if name.primary]
    for name in primaries:
        if any(primary_language(tag) == label_language for tag in name.languages):
            return name
    if primaries:
        return primaries[0]
    return found[0] if found else None


def labels_from_record(
    jsonld: Mapping[str, Any], label_language: str, known: Equivalents
) -> tuple[dict[str, str], str]:
    """Return ``(labels_by_lang, default_label)`` for a Linked Art record.

    ``labels_by_lang`` does not depend on ``label_language``; ``default_label`` prefers a primary
    name in it (``primary_name``).
    """
    return labels_from_names(list(iter_names(jsonld, known)), jsonld, label_language)


def labels_from_names(
    names: Sequence[NameLabel], jsonld: Mapping[str, Any], label_language: str
) -> tuple[dict[str, str], str]:
    """``labels_from_record`` of a record whose names have been read, first choice first."""
    primaries = [name for name in names if name.primary]
    labels: dict[str, str] = {}
    for name in primaries or names:
        for tag in name.languages:
            labels.setdefault(tag, name.content)
    return labels, _default_label(jsonld, names, label_language)


def _default_label(
    jsonld: Mapping[str, Any], names: Sequence[NameLabel], label_language: str
) -> str:
    """``primary_name``'s content, else the root ``_label``, else the record ``id``."""
    name = primary_name(names, label_language)
    if name is not None:
        return name.content
    label = jsonld.get("_label")
    if isinstance(label, str) and label.strip():
        return label
    record_id = jsonld.get("id")
    return record_id if isinstance(record_id, str) else ""
