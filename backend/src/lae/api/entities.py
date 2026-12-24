"""``GET /api/entities/card?uri=``: the core details of one entity (issue #348, ADR-0077).

What the editor's reference card shows of the entity a record refers to, so that a person can
tell which "Cognition" it is without leaving the form. Any signed-in user may ask, as for reading
a record (``current_user``).

**PostgreSQL only, two statements by primary or unique key**: the entity (``_ENTITY``) and the
labels of its classes and parents (``_LABELS``). Nothing outside is fetched; an image is
only an address, which the browser asks for a thumbnail of. Every list and text is cut
(``MAX_*``), whatever the record holds.

**Language** (issue #360): every name and description is the first there is of: the languages the
caller asks for, no language, English, the default label (``card_chain``). A language is read
from the record's own names, also through the ``equivalent`` of a language that is a record here
(``labels_of``): the ``labels`` of ``entity_labels`` have such a name under ``und``.

**Equivalents**: the entity's addresses in AAT, ULAN, TGN, LCSH and LCNAF, its own included; no
other address is given (``equivalents_of``).

``kind`` says what the address is:

- ``record``: a published record here. An address the record had before (an alias of a bulk load,
  or a record merged into it) answers with that record, whose ``uri`` then differs from the one
  asked for.
- ``draft``: a record here that has never been published. Only its class and name are given.
- ``deleted``: a record here that was deleted.
- ``authority``: an entity of a sidecar dataset (``source``: ``aat``, ``ulan``, ``tgn``, …). Its
  label, class, main type, dates or parent are all PostgreSQL holds of it.
- ``unknown``: nothing here knows the address. This is an answer (200), not an error: a reference
  to something outside is allowed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from enum import StrEnum
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Text, Uuid, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import FALLBACK_LOCALE, parse_accept_language
from lae.auth import CurrentUser, current_user
from lae.autocomplete.facts import life_dates
from lae.db.session import get_session
from lae.labels.extract import labels_from_record
from lae.labels.langtags import UNDETERMINED, aat_id, language_tag, primary_language
from lae.labels.transclude import match_label, resolve_label
from lae.logging import bind_log_context
from lae.reader.iiif import as_list, find_iiif
from lae.search.common import LabelRow, parent_label

MAX_URI: Final = 2048
MAX_CLASSIFICATIONS: Final = 6
MAX_IDENTIFIERS: Final = 3
MAX_TEXT: Final = 200
"""Characters of a label or an identifier."""
MAX_DESCRIPTION: Final = 300
MAX_PARENTS: Final = 50
"""Parents whose labels are read to find the one shown."""

DESCRIPTION_TYPES: Final = ("300435416", "300026032")
"""AAT ids of the statement types that describe an entity, best first: description, summary."""

THUMBNAIL: Final = "/full/200,/0/default.jpg"
"""IIIF Image API 2 and 3 request for a small image; a width alone is in compliance level 1."""

_ENTITY: Final = text(
    """
WITH RECURSIVE named(id, hops) AS (
  (SELECT id, 0 FROM records WHERE uri = :uri
   UNION ALL SELECT record_id, 0 FROM record_aliases WHERE alias_uri = :uri
   LIMIT 1)
  UNION ALL
  SELECT r.merged_into, n.hops + 1 FROM named n JOIN records r ON r.id = n.id
  WHERE r.status = 'merged' AND r.merged_into IS NOT NULL AND n.hops < 10
)
SELECT r.id AS record_id, r.uri AS record_uri, r.type AS record_type, r.version,
       r.status::text AS status, left(r.data ->> '_label', 200) AS record_label,
       jsonb_path_query_array(r.data, 'lax $.classified_as[0 to 5]') AS classified_as,
       jsonb_path_query_array(
         jsonb_path_query_array(r.data, 'lax $.identified_by[*] ? (@.type == "Identifier")'),
         'lax $[0 to 2]') AS identifiers,
       jsonb_path_query_array(
         jsonb_path_query_array(r.data, 'lax $.identified_by[*] ? (@.type == "Name")'),
         'lax $[0 to 299]') AS names,
       jsonb_path_query_array(
         jsonb_path_query_array(r.data, 'lax $.equivalent[*].id ? (@ like_regex
           "^https?://(vocab[.]getty[.]edu/(aat|ulan|tgn)|id[.]loc[.]gov/authorities)/")'),
         'lax $[0 to 49]') AS equivalents,
       jsonb_path_query_array(r.data, 'lax $.referred_to_by[0 to 19]') AS statements,
       jsonb_path_query_array(r.data, 'lax $.representation[0 to 4]') AS representation,
       e.type, e.labels, e.default_label, e.source, e.primary_classification,
       a.born, a.died, a.parents
FROM (SELECT 1) one
LEFT JOIN (SELECT id FROM named ORDER BY hops DESC LIMIT 1) n ON true
LEFT JOIN records r ON r.id = n.id
LEFT JOIN entity_labels e ON e.uri = COALESCE(r.uri, :uri) AND e.status = 'published'
LEFT JOIN autocomplete_entities a ON a.uri = e.uri
"""
).columns(
    record_id=Uuid,
    classified_as=JSONB,
    identifiers=JSONB,
    names=JSONB,
    equivalents=JSONB,
    statements=JSONB,
    representation=JSONB,
    labels=JSONB,
    parents=JSONB,
)
"""The record or label row of an address, and the first few of each property the card shows (of
``equivalent``, 50 of the authorities' addresses; ``equivalents_of`` checks each in full)."""

_LABELS: Final = (
    text(
        """
SELECT e.uri, e.type, e.labels, e.default_label, e.source, e.usage_count,
       jsonb_path_query_array(
         jsonb_path_query_array(r.data, 'lax $.identified_by[*] ? (@.type == "Name")'),
         'lax $[0 to 299]') AS names
FROM entity_labels e LEFT JOIN records r ON r.uri = e.uri AND e.source = 'local'
WHERE e.uri = ANY(:uris)
"""
    )
    .bindparams(bindparam("uris", type_=ARRAY(Text)))
    .columns(labels=JSONB, names=JSONB)
)
"""The label rows of the concepts and places a card names, with the names of the records here."""

_GETTY: Final = re.compile(r"https?://vocab\.getty\.edu/(aat|ulan|tgn)/([0-9]{1,20})")
_LOC: Final = re.compile(
    r"https?://id\.loc\.gov/authorities/(subjects|names)/([a-z]{1,4}[0-9]{1,20}(?:-[0-9]{1,10})?)"
)

router = APIRouter(prefix="/api/entities", tags=["entities"])


class EntityKind(StrEnum):
    """What an address is (see the module docstring)."""

    RECORD = "record"
    DRAFT = "draft"
    DELETED = "deleted"
    AUTHORITY = "authority"
    UNKNOWN = "unknown"


class CardConcept(BaseModel):
    """A concept a card names."""

    uri: str | None
    label: str | None
    """``None`` if nothing here has a label for it (the client may, from its Value Sets)."""


class Authority(StrEnum):
    """An authority whose records a card links to, in the order they are listed."""

    AAT = "aat"
    ULAN = "ulan"
    TGN = "tgn"
    LCSH = "lcsh"
    LCNAF = "lcnaf"


class CardEquivalent(BaseModel):
    """The record of the same entity in an authority."""

    authority: Authority
    identifier: str
    """The authority's own, e.g. ``300404670`` or ``sh85027742``."""
    uri: str
    """An ``http`` or ``https`` address in that authority, as the record has it."""


class CardIdentifier(BaseModel):
    """An identifier of the entity."""

    content: str
    type: CardConcept | None


class EntityCard(BaseModel):
    """The core details of one entity."""

    uri: str
    """The entity's address: not the one asked for when that was an earlier one of a record."""
    kind: EntityKind
    type: str | None = None
    label: str | None = None
    context: str | None = None
    """As in autocomplete: the life dates of a person, the parent of a place or concept."""
    source: str | None = None
    """``local``, or the sidecar dataset."""
    record_id: UUID | None = None
    classifications: list[CardConcept] = Field(default_factory=list)
    identifiers: list[CardIdentifier] = Field(default_factory=list)
    equivalents: list[CardEquivalent] = Field(default_factory=list)
    """By authority, then identifier. The entity's own address is one if it is in an authority."""
    description: str | None = None
    image: str | None = None
    """The address of a small image, from a IIIF image service."""


def _cut(value: str, limit: int) -> str:
    """``value`` on one line, cut at a word when it is longer than ``limit`` characters."""
    line = " ".join(value[: 4 * limit].split())
    if len(line) <= limit:
        return line
    start = line[: limit - 1]
    head, _, tail = start.rpartition(" ")
    return (head if head and len(tail) < 40 else start).rstrip(" ,;:") + "…"


def _objects(value: Any) -> Iterator[Mapping[str, Any]]:
    return (item for item in as_list(value) if isinstance(item, Mapping))


def _content(node: Mapping[str, Any]) -> str | None:
    content = node.get("content")
    return content if isinstance(content, str) and content.strip() else None


def _uri(node: Mapping[str, Any]) -> str | None:
    uri = node.get("id")
    return uri if isinstance(uri, str) and uri else None


def _aat_ids(node: Mapping[str, Any]) -> set[str]:
    """The AAT concepts ``node`` is classified as, itself or by ``equivalent`` (LUX's types)."""
    uris = [
        _uri(concept)
        for given in _objects(node.get("classified_as"))
        for concept in (given, *_objects(given.get("equivalent")))
    ]
    return {found for uri in uris if uri is not None and (found := aat_id(uri)) is not None}


def card_chain(asked: Sequence[str]) -> list[str]:
    """The order a card's texts are chosen in, as language ranges for ``match_label``, from the
    ranges the caller asks for: theirs, then ``und`` (no language), then English.

    A range is followed by its base language (``fr-CA``, ``fr``), after the last of its variants.
    English asked for after another language is the usual end of a browser's list, not the
    language of its user, so ``und`` goes before it.
    """
    chain: list[str] = []
    for index, tag in enumerate(asked):
        base = primary_language(tag)
        last = all(primary_language(other) != base for other in asked[index + 1 :])
        chain.extend(item for item in ((tag, base) if last else (tag,)) if item not in chain)
    if not chain or primary_language(chain[0]) != FALLBACK_LOCALE:
        english = (i for i, tag in enumerate(chain) if primary_language(tag) == FALLBACK_LOCALE)
        chain.insert(next(english, len(chain)), UNDETERMINED)
    else:
        chain.append(UNDETERMINED)
    if FALLBACK_LOCALE not in chain:
        chain.append(FALLBACK_LOCALE)
    return chain


def reader_languages(request: Request) -> list[str]:
    """FastAPI dependency: ``card_chain`` of the caller's ``Accept-Language``."""
    return card_chain(parse_accept_language(request.headers.get("accept-language")))


def _language(node: Mapping[str, Any]) -> str:
    """The tag of ``node``'s first language: as ``language_tag`` has it, else as it has one of
    that language's ``equivalent`` (a loaded record names a language that is a record here)."""
    language = next(_objects(node.get("language")), None)
    if language is None:
        return UNDETERMINED
    tags = (language_tag(given) for given in (language, *_objects(language.get("equivalent"))))
    return next((tag for tag in tags if tag != UNDETERMINED), UNDETERMINED)


def labels_of(names: Any, stored: Mapping[str, str]) -> dict[str, str]:
    """Tag to label, from an entity's ``Name`` nodes by the rule of ``labels_from_record``, with
    the languages and the Primary Name type that only an ``equivalent`` tells; ``stored`` (the
    ``entity_labels`` row) for the rest, and for an entity without names here."""
    read = [
        {
            **name,
            "language": {"notation": _language(name)},
            "classified_as": [
                concept
                for given in _objects(name.get("classified_as"))
                for concept in (given, *_objects(given.get("equivalent")))
            ],
        }
        for name in _objects(names)
    ]
    found, _ = labels_from_record({"identified_by": read}, FALLBACK_LOCALE)
    kept = {tag: label for tag, label in stored.items() if not found or tag != UNDETERMINED}
    return {**kept, **found}


def equivalents_of(uris: Iterable[Any]) -> list[CardEquivalent]:
    """Those of ``uris`` that are records of the five authorities, by authority and identifier;
    one for the ``http`` and ``https`` forms of an address. Anything else is left out: the
    client makes a link of each."""
    found: dict[tuple[int, str], CardEquivalent] = {}
    for uri in uris:
        if not isinstance(uri, str):
            continue
        if match := _GETTY.fullmatch(uri):
            authority = Authority(match[1])
        elif match := _LOC.fullmatch(uri):
            authority = Authority.LCSH if match[1] == "subjects" else Authority.LCNAF
        else:
            continue
        key = (list(Authority).index(authority), match[2])
        found.setdefault(key, CardEquivalent(authority=authority, identifier=match[2], uri=uri))
    return [found[key] for key in sorted(found)]


def description_of(statements: Any, chain: Sequence[str]) -> str | None:
    """The text that describes the entity: of the best type there is, in the first language of
    ``chain`` it is written in, else its first. No other statement (a credit line, the
    provenance) stands in for a description."""
    texts = [(node, content) for node in _objects(statements) if (content := _content(node))]
    for wanted in DESCRIPTION_TYPES:
        by_language: dict[str, str] = {}
        for node, content in texts:
            if wanted in _aat_ids(node):
                by_language.setdefault(_language(node), content)
        if by_language:
            found = match_label(by_language, chain) or next(iter(by_language.values()))
            return _cut(found, MAX_DESCRIPTION)
    return None


def thumbnail_of(representation: Any) -> str | None:
    """A small image from the first IIIF image service. Another image is left out: its address
    may be a file of any size."""
    found = find_iiif({"representation": representation})
    if found is None or found.image_service is None:
        return None
    address = found.image_service + THUMBNAIL
    return address if len(address) <= MAX_URI else None


class _Concepts:
    """Labels of concepts for the caller, from the rows read for them."""

    def __init__(self, rows: Mapping[str, LabelRow], chain: Sequence[str]) -> None:
        self.rows = rows
        self.chain = chain

    def named(self, node: Mapping[str, Any]) -> CardConcept | None:
        """The concept ``node`` refers to; ``None`` if it has neither a label nor an address."""
        uri = _uri(node)
        row = None if uri is None else self.rows.get(uri)
        if row is not None:
            label: Any = resolve_label(row.labels, row.default_label, self.chain)
        else:
            label = node.get("_label")
        named = _cut(label, MAX_TEXT) if isinstance(label, str) and label.strip() else None
        if uri is not None and "/node/" in uri:
            uri = None  # described in place: its internal address is never given out
        return None if uri is None and named is None else CardConcept(uri=uri, label=named)


async def _label_rows(session: AsyncSession, uris: Iterable[str]) -> dict[str, LabelRow]:
    """The label rows of ``uris`` (one query), by URI, their labels as ``labels_of`` has them."""
    wanted = sorted(set(uris))
    if not wanted:
        return {}
    rows = {}
    for *columns, names in await session.execute(_LABELS, {"uris": wanted}):
        row = LabelRow(*columns)
        rows[row.uri] = replace(row, labels=labels_of(names, row.labels))
    return rows


@router.get("/card")
async def entity_card(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    chain: Annotated[list[str], Depends(reader_languages)],
    uri: Annotated[
        str,
        Query(
            min_length=1,
            max_length=MAX_URI,
            pattern=r"^[^\x00]+$",  # PostgreSQL has no U+0000
            description="The entity's address",
        ),
    ],
) -> EntityCard:
    """What is known here about the entity ``uri`` (see the module docstring)."""
    bind_log_context(user_id=user.id)
    row = (await session.execute(_ENTITY, {"uri": uri})).one()
    if row.record_id is not None and row.status != "active":
        return EntityCard(uri=row.record_uri, kind=EntityKind.DELETED, type=row.record_type)
    if row.record_id is not None and row.version == 0:
        return EntityCard(
            uri=row.record_uri,
            kind=EntityKind.DRAFT,
            type=row.record_type,
            label=row.record_label,
            record_id=row.record_id,
        )
    if row.record_id is None and row.type is None:
        return EntityCard(uri=uri, kind=EntityKind.UNKNOWN, equivalents=equivalents_of([uri]))

    main_type = row.primary_classification
    classes = list(_objects(row.classified_as)) or ([{"id": main_type}] if main_type else [])
    identifiers = [
        (node, content) for node in _objects(row.identifiers) if (content := _content(node))
    ]
    kinds = [next(_objects(node.get("classified_as")), None) for node, _ in identifiers]
    parents = dict(list((row.parents or {}).items())[:MAX_PARENTS])
    wanted = {found for node in (*classes, *kinds) if node is not None and (found := _uri(node))}
    rows = await _label_rows(session, wanted | parents.keys())
    concepts = _Concepts(rows, chain)

    label = (
        row.record_label
        if row.labels is None
        else resolve_label(labels_of(row.names, row.labels), row.default_label, chain)
    )
    context = life_dates(row.born, row.died) or parent_label(parents, rows, chain)
    address = uri if row.record_id is None else row.record_uri
    return EntityCard(
        uri=address,
        kind=EntityKind.AUTHORITY if row.record_id is None else EntityKind.RECORD,
        type=row.type or row.record_type,
        label=None if label is None else _cut(label, MAX_TEXT),
        context=None if context is None else _cut(context, MAX_TEXT),
        source=row.source or "local",
        record_id=row.record_id,
        classifications=[
            named for node in classes[:MAX_CLASSIFICATIONS] if (named := concepts.named(node))
        ],
        identifiers=[
            CardIdentifier(
                content=_cut(content, MAX_TEXT),
                type=None if kind is None else concepts.named(kind),
            )
            for (_, content), kind in zip(identifiers, kinds, strict=True)
        ],
        equivalents=equivalents_of([address, *(row.equivalents or [])]),
        description=description_of(row.statements, chain),
        image=thumbnail_of(row.representation),
    )
