"""Public dereference of record URIs: ``/id/{uuid}`` and ``/id/{uuid}/node/{nid}``.

Phase 1, Step 1.6 (spec §3.3, §3.4, §6.6, §12; decisions A6, A7, D8). These routes never require
authentication and never expose draft data (conventions §9): a record that was never published
(``version = 0``) is 404.

``GET /id/{uuid}`` negotiates the representation on ``Accept``:

- ``application/ld+json`` (with or without the Linked Art ``profile`` parameter; also
  ``application/json``): JSON-LD served as ``application/ld+json;profile="<context URL>"``;
- ``text/turtle``: Turtle (``lae.rdf.to_turtle``);
- ``text/html``, ``*/*``, no ``Accept``, or nothing acceptable: the Public Reader page
  (``lae.reader``, Step 1.21), with links to the two serializations.

Browsers cannot set ``Accept`` on a link, so ``?format=jsonld|ttl|html`` overrides it; the HTML
page links to ``?format=jsonld`` and ``?format=ttl``. ``?version=N`` serves the stored JSON-LD of
version N (``lae.api.records.load_version``) in any of the three representations.

Every representation is made from one public document: the stored JSON-LD after
``strip_internal_iris`` (applied here and nowhere else on this path, conventions §4), with
``_label`` transcluded for the languages asked for (``hydrate_labels``): those of
``Accept-Language``, and for the HTML page of a signed-in session the user's stored list before
them (``lae.api.deps.public_chain``). JSON-LD and Turtle are public documents, the same for
everybody. Embedded nodes
are therefore anonymous (blank nodes in Turtle). Derived node IRIs (ADR-0021) exist only in the
RDF sent to QLever, never in JSON-LD, so they cannot appear either; an embedded node that came
with an ``id`` of its own keeps that original ``id``, as stored.

**Aliases (ADR-0030).** A record re-minted by a bulk load keeps its old URI in
``record_aliases``. The editor is only ever asked for URIs on its own host (the host of
``Settings.base_uri``), so those are the aliases it can serve: a request for one answers 301 with
the record's canonical URI, keeping ``?format``. ``GET /id/{anything}`` that is not a record does
this lookup itself; a request no route matches reaches ``alias_fallback`` through the
application's 404 handler (``lae.app``), so an alias anywhere on the host is redirected. An alias
on another host cannot be redirected from here; it resolves in data, through ``lae.aliases``.

Status: ``deleted`` → 410; ``merged`` → 301 to the URI of ``merged_into`` (keeping ``?format``,
dropping ``?version``). The status is checked before the version, and before ``Accept-Datetime``.

**Memento** (RFC 7089; Step 2.16, ADR-0055). ``/id/{uuid}`` is the Original Resource and its own
TimeGate: ``Accept-Datetime`` selects a stored version (``lae.api.versions.resolve_version``, which
also resolves ``?version=N``), answered 200 with ``Memento-Datetime`` and ``Content-Location``
(the Memento's URI ``?version=N``). Every answer carries ``Link`` with ``rel="original timegate"``
and ``rel="timemap"``; without ``?version`` it varies on ``Accept-Datetime`` too, and ``?version=N``
answers carry ``Memento-Datetime``. ``GET /id/{uuid}/timemap`` lists every version in
``application/link-format``; its status is checked as here (a merged record's TimeMap redirects
to the target's).

Caching: ``ETag`` is weak, ``W/"<entity tag of the stored version>-<representation>"``; the
record's ``etag`` for the current version, a hash of the snapshot for ``?version=N``. It is weak
because transcluded labels may change without the record changing. ``If-None-Match`` (weak
comparison, or ``*``) is answered with 304. ``Last-Modified`` is when the version was published.
``Vary: Accept, Accept-Language`` (and ``Accept-Datetime`` without ``?version``). The HTML page
also depends on the reader's own code, template and strings, and shows an "Edit" link to a
signed-in session, so its tag carries ``lae.reader.render.fingerprint()`` and, for a session,
``-edit`` and a digest of the order of languages, so that a user who changes their stored list is
not answered with 304. Every tag ends in the version of the rule labels are derived by
(``LABELS_VERSION``): the same record shows others when it changes. The session middleware adds
``Cookie`` to its ``Vary`` because it reads the session (ADR-0031).

``GET /id/{uuid}/node/{nid}`` answers 303 with the record URI for any node id that
``lae.ids.record_id_from_uri`` accepts: a UUIDv7 internal node id or a UUIDv5 derived one
(ADR-0021). Internal node IRIs appear in SPARQL results, so they must dereference (ADR-0003).
Anything else is 404. The record itself is not looked up; its URI answers for its status.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Sequence
from datetime import UTC
from email.utils import format_datetime
from enum import StrEnum
from typing import Annotated, Any, Final
from uuid import UUID

import orjson
from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from lae.aliases import resolve_local_alias
from lae.api.deps import public_chain
from lae.api.records import (
    INVALID_ACCEPT_DATETIME,
    JSONLD_MEDIA_TYPE,
    RecordVersion,
    check_status,
    context_url,
    not_found,
    ordered_record,
)
from lae.api.versions import (
    Memento,
    Resolved,
    Selection,
    http_date,
    mementos,
    resolve_version,
)
from lae.app import get_app_settings
from lae.auth.oidc import has_signed_in_session, session_principal
from lae.db.models import Record
from lae.db.session import get_session
from lae.ids import record_id_from_uri, record_uri
from lae.labels.extract import LABELS_VERSION
from lae.labels.transclude import hydrate_labels
from lae.logging import bind_log_context, get_logger
from lae.projection import strip_internal_iris
from lae.rdf import to_turtle
from lae.reader.assets import SCRIPT_SRC
from lae.reader.i18n import catalogue_for
from lae.reader.render import fingerprint, render_page
from lae.reader.view import PageVersion, build_page
from lae.settings import Settings
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

TURTLE_MEDIA_TYPE: Final = "text/turtle"
HTML_MEDIA_TYPE: Final = "text/html"

VARY: Final = "Accept, Accept-Language"
"""Request headers every representation depends on."""

TIMEGATE_VARY: Final = "Accept, Accept-Language, Accept-Datetime"
"""``Vary`` of ``/id/{uuid}`` without ``?version``: it is its own TimeGate (RFC 7089 §4.1)."""

LINK_FORMAT_MEDIA_TYPE: Final = "application/link-format"
"""The media type of a TimeMap (RFC 7089 §5, RFC 6690)."""

TIMEMAP_PATH: Final = "/timemap"
"""Appended to a record URI: its TimeMap (URI-T)."""

EDIT_VARIANT: Final = "-edit"
"""Suffix of the HTML entity tag for a signed-in session."""


class Representation(StrEnum):
    """A representation of a record; the value is what ``?format=`` takes."""

    HTML = "html"
    JSONLD = "jsonld"
    TURTLE = "ttl"


NEGOTIATED: Final[tuple[tuple[Representation, tuple[str, ...]], ...]] = (
    (Representation.HTML, (HTML_MEDIA_TYPE,)),
    (Representation.JSONLD, (JSONLD_MEDIA_TYPE, "application/json")),
    (Representation.TURTLE, (TURTLE_MEDIA_TYPE,)),
)
"""Media types answered by each representation, in order of preference for ties."""

_ETAGC: Final = re.compile(r"[\x21\x23-\x7e]+")
"""RFC 9110 ``etagc``: what may stand between the quotes of an entity tag."""

router = APIRouter(prefix="/id", tags=["public"])

logger = get_logger(__name__)


def jsonld_content_type(context_version: int) -> str:
    """``application/ld+json;profile="<pinned context URL>"`` (the Linked Art profile)."""
    return f'{JSONLD_MEDIA_TYPE};profile="{context_url(context_version)}"'


def _accept_entries(accept: str) -> list[tuple[str, float]]:
    """Return the ``(media range, q)`` pairs of an ``Accept`` value; malformed ones are skipped."""
    entries: list[tuple[str, float]] = []
    for entry in accept.split(","):
        media_range, *parameters = entry.split(";")
        media_range = media_range.strip().lower()
        if media_range.count("/") != 1:
            continue
        quality = 1.0
        for parameter in parameters:
            name, _, value = parameter.partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = -1.0
        if 0.0 <= quality <= 1.0:
            entries.append((media_range, quality))
    return entries


def _specificity(media_range: str, media_type: str) -> int | None:
    """2 if the range names the type, 1 for ``type/*``, 0 for ``*/*``; ``None`` if no match."""
    if media_range == media_type:
        return 2
    if media_range == "*/*":
        return 0
    major, _, minor = media_range.partition("/")
    if minor == "*" and media_type.startswith(major + "/"):
        return 1
    return None


def negotiate(accept: str | None) -> Representation:
    """Choose a representation for an ``Accept`` header (RFC 9110 §12.5.1).

    Each representation takes the ``q`` of the most specific range matching one of its media
    types. The highest ``q`` wins, then a type named explicitly over a wildcard, then the order of
    ``NEGOTIATED``. Without ``Accept``, or with nothing acceptable, HTML.
    """
    if not accept:
        return Representation.HTML
    entries = _accept_entries(accept)
    best: tuple[float, int, int] | None = None
    chosen = Representation.HTML
    for rank, (representation, media_types) in enumerate(NEGOTIATED):
        matches = [
            (specificity, quality)
            for media_type in media_types
            for media_range, quality in entries
            if (specificity := _specificity(media_range, media_type)) is not None
        ]
        if not matches:
            continue
        specificity, quality = max(matches, key=lambda match: match[0])
        if quality <= 0:
            continue
        score = (quality, specificity, -rank)
        if best is None or score > best:
            best, chosen = score, representation
    return chosen


def entity_tag(version_etag: str, representation: Representation, variant: str = "") -> str:
    """Return the weak ``ETag`` of one representation (and ``variant``) of a stored version."""
    opaque = version_etag if _ETAGC.fullmatch(version_etag) else _hash(version_etag)
    return f'W/"{opaque}-{representation.value}{variant}-l{LABELS_VERSION}"'


def html_variant(signed_in: bool, chain: Sequence[str]) -> str:
    """The part of the HTML entity tag that is not the record: reader build and, for a signed-in
    session, the "Edit" link and the order of languages ``chain``."""
    if not signed_in:
        return f"-{fingerprint()}"
    order = hashlib.sha256(" ".join(chain).encode()).hexdigest()[:8]
    return f"-{fingerprint()}{EDIT_VARIANT}-{order}"


def memento_headers(uri: str, resolved: Resolved) -> dict[str, str]:
    """``Vary``, ``Link`` and, for a Memento, ``Memento-Datetime`` and ``Content-Location``.

    ``/id/{uuid}`` is the Original Resource and its own TimeGate (RFC 7089 §4.1, pattern 1.2):
    every answer links the original and the TimeMap and varies on ``Accept-Datetime``; one that
    ``Accept-Datetime`` chose is a Memento, ``Content-Location`` its URI-M
    (``?version=N``). ``?version=N`` is the URI-M itself: a Memento that does not vary on
    ``Accept-Datetime`` (§4.1.2 "MUST NOT").
    """
    links = f'<{uri}>; rel="original timegate", <{uri}{TIMEMAP_PATH}>; rel="timemap"; ' + (
        f'type="{LINK_FORMAT_MEDIA_TYPE}"'
    )
    headers = {"Link": links}
    if resolved.selection is Selection.VERSION:
        headers["Vary"] = VARY
    else:
        headers["Vary"] = TIMEGATE_VARY
    if resolved.selection is not Selection.CURRENT:
        headers["Memento-Datetime"] = http_date(resolved.found.modified)
    if resolved.selection is Selection.DATETIME:
        headers["Content-Location"] = f"{uri}?version={resolved.found.version}"
    return headers


def _hash(text: str) -> str:
    return hashlib.blake2b(text.encode(), digest_size=16).hexdigest()


def if_none_match(header: str | None, etag: str) -> bool:
    """Return whether ``If-None-Match`` matches ``etag`` (``*`` or weak comparison)."""
    if header is None:
        return False
    if header.strip() == "*":
        return True
    opaque = etag.removeprefix("W/")
    return any(candidate.strip().removeprefix("W/") == opaque for candidate in header.split(","))


async def public_document(
    found: RecordVersion,
    uri: str,
    chain: list[str],
    session: AsyncSession,
    *,
    label_languages: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The JSON-LD every public representation is made from: stripped, labels transcluded.

    ``label_languages`` receives the language of each transcluded label (``hydrate_labels``).
    """
    stripped = strip_internal_iris(found.data, uri)
    return await hydrate_labels(stripped, chain, session, languages=label_languages)


def reader_page(
    document: dict[str, Any],
    *,
    record: Record,
    found: RecordVersion,
    version: int | None,
    chain: list[str],
    signed_in: bool,
    label_languages: dict[str, str],
    known: Equivalents,
    settings: Settings,
) -> str:
    """Render the Public Reader page of a public document."""
    catalogue = catalogue_for(chain)
    page = build_page(
        document,
        record_id=record.id,
        chain=chain,
        catalogue=catalogue,
        base_uri=settings.base_uri,
        label_languages=label_languages,
        preferred_language=settings.label_language,
        known=known,
        version=PageVersion(version, record.version, found.modified),
        signed_in=signed_in,
        script_src=SCRIPT_SRC,
        jsonld_type=jsonld_content_type(found.context_version),
    )
    return render_page(page, catalogue)


def parse_record_id(value: str, base_uri: str) -> UUID | None:
    """Return the record id of a ``{uuid}`` path segment in canonical form, else ``None``."""
    record_id = record_id_from_uri(base_uri + value, base_uri=base_uri)
    if record_id is None or "/" in value:
        return None
    return record_id


def _sent_path(request: Request) -> str:
    """The request path as it was sent (percent-encoding kept), as alias URIs are stored."""
    raw = request.scope.get("raw_path")
    if isinstance(raw, bytes):
        return raw.decode("latin-1").partition("?")[0]
    return request.url.path


async def alias_redirect(
    request: Request, session: AsyncSession, settings: Settings
) -> Response | None:
    """Return a 301 to the canonical record URI if this request is for an alias, else ``None``.

    The alias is looked up as a URI on the host of ``settings.base_uri`` with the request's path
    (``lae.aliases.local_alias_candidates``). ``?format=`` is passed on unless the query string
    was part of the alias itself.
    """
    query = request.url.query
    found = await resolve_local_alias(session, _sent_path(request), query, settings.base_uri)
    if found is None:
        return None
    alias, record_id = found
    location = record_uri(record_id, base_uri=settings.base_uri)
    format_ = request.query_params.get("format")
    if format_ in {member.value for member in Representation} and "?" not in alias:
        location += f"?format={format_}"
    bind_log_context(record_id=record_id)
    return Response(status_code=status.HTTP_301_MOVED_PERMANENTLY, headers={"Location": location})


async def alias_fallback(request: Request) -> Response | None:
    """``alias_redirect`` for a request that matched no route (called by the 404 handler).

    Only ``GET`` and ``HEAD`` are redirected. Opens its own session; a failure to look the alias
    up is logged and treated as "not an alias", so the caller still answers 404.
    """
    if request.method not in ("GET", "HEAD"):
        return None
    sessionmaker = getattr(request.app.state, "sessionmaker", None)
    if sessionmaker is None:
        return None
    try:
        async with sessionmaker() as session:
            return await alias_redirect(request, session, request.app.state.settings)
    except Exception as error:  # noqa: BLE001 - the 404 must still be answered
        logger.warning("alias_lookup_failed", path=request.url.path, error=repr(error))
        return None


@router.get(
    "/{record_uuid}",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {
            "content": {JSONLD_MEDIA_TYPE: {}, TURTLE_MEDIA_TYPE: {}, HTML_MEDIA_TYPE: {}}
        },
        status.HTTP_301_MOVED_PERMANENTLY: {
            "description": "Merged (LAE-REC-003), or an alias of a re-minted record"
        },
        status.HTTP_304_NOT_MODIFIED: {"description": "If-None-Match matched"},
        status.HTTP_400_BAD_REQUEST: {
            "description": f"Malformed Accept-Datetime ({INVALID_ACCEPT_DATETIME})"
        },
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001, LAE-REC-004"},
        status.HTTP_410_GONE: {"description": "Deleted (LAE-REC-002)"},
    },
)
async def dereference(
    record_uuid: str,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    version: Annotated[int | None, Query(description="Serve this stored version")] = None,
    format_: Annotated[
        Representation | None, Query(alias="format", description="Overrides Accept")
    ] = None,
) -> Response:
    """Serve a published record as JSON-LD, Turtle, or HTML (see the module docstring)."""
    record_id = parse_record_id(record_uuid, settings.base_uri)
    record = None if record_id is None else await session.get(Record, record_id)
    if record is None:
        # Not a record of this installation: perhaps the URI one had before it was re-minted.
        redirect = await alias_redirect(request, session, settings)
        if redirect is not None:
            return redirect
        raise not_found()
    bind_log_context(record_id=record_id)
    if record.version < 1:
        raise not_found()
    merged_location = ""
    if record.merged_into is not None:
        merged_location = record_uri(record.merged_into, base_uri=settings.base_uri)
        if format_ is not None:
            merged_location += f"?format={format_.value}"
    check_status(record, merged_location)
    resolved = await resolve_version(
        session, record, version=version, accept_datetime=request.headers.get("accept-datetime")
    )
    found = resolved.found
    representation = format_ or negotiate(request.headers.get("accept"))
    is_html = representation is Representation.HTML
    signed_in = is_html and has_signed_in_session(request)
    reader = await session_principal(request, session) if signed_in else None
    chain = public_chain(request, reader, settings)
    headers = {
        "ETag": entity_tag(
            found.etag, representation, html_variant(signed_in, chain) if is_html else ""
        ),
        "Last-Modified": format_datetime(found.modified.astimezone(UTC), usegmt=True),
        **memento_headers(record.uri, resolved),
    }
    if if_none_match(request.headers.get("if-none-match"), headers["ETag"]):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    label_languages: dict[str, str] = {}
    document = await public_document(
        found, record.uri, chain, session, label_languages=label_languages
    )
    if representation is Representation.JSONLD:
        return Response(
            orjson.dumps(ordered_record(document)),
            media_type=jsonld_content_type(found.context_version),
            headers=headers,
        )
    if representation is Representation.TURTLE:
        turtle = await asyncio.to_thread(to_turtle, document, found.context_version)
        return Response(turtle, media_type=TURTLE_MEDIA_TYPE, headers=headers)
    page = reader_page(
        document,
        record=record,
        found=found,
        version=None if resolved.selection is Selection.CURRENT else found.version,
        chain=chain,
        signed_in=signed_in,
        label_languages=label_languages,
        known=await recognised_in(session),
        settings=settings,
    )
    return Response(page, media_type=HTML_MEDIA_TYPE, headers=headers)


# HEAD answers as GET does (the server sends no body): a client checking where a merged record
# went, or whether a record is gone, gets the same status and headers (Step 2.6, contract 2.6
# §3.8 item 51). Not in the OpenAPI document: it is the GET operation.
router.add_api_route(
    "/{record_uuid}",
    dereference,
    methods=["HEAD"],
    response_class=Response,
    include_in_schema=False,
)


def link_format_timemap(uri: str, every: list[Memento]) -> str:
    """The TimeMap of ``uri`` in link format (RFC 7089 §5.1.1): original, self, the Mementos."""
    lines = [
        f'<{uri}>; rel="original timegate"',
        f'<{uri}{TIMEMAP_PATH}>; rel="self"; type="{LINK_FORMAT_MEDIA_TYPE}"; '
        f'from="{http_date(every[0].datetime)}"; until="{http_date(every[-1].datetime)}"',
    ]
    last = len(every) - 1
    for index, memento in enumerate(every):
        rel = " ".join(
            word
            for word, keep in (("first", index == 0), ("last", index == last), ("memento", True))
            if keep
        )
        lines.append(
            f'<{uri}?version={memento.version}>; rel="{rel}"; '
            f'datetime="{http_date(memento.datetime)}"'
        )
    return ",\n".join(lines) + "\n"


@router.get(
    "/{record_uuid}" + TIMEMAP_PATH,
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {LINK_FORMAT_MEDIA_TYPE: {}}},
        status.HTTP_301_MOVED_PERMANENTLY: {
            "description": "Merged (LAE-REC-003): the TimeMap of the record it was merged into"
        },
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
        status.HTTP_410_GONE: {"description": "Deleted (LAE-REC-002)"},
    },
)
async def timemap(
    record_uuid: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    """The record's TimeMap (RFC 7089 §5): every published version with its datetime.

    The status is checked as ``/id/{uuid}`` checks it: a deleted record is 410, a merged one 301
    to the TimeMap of the record it was merged into, a never-published one 404.
    """
    record_id = parse_record_id(record_uuid, settings.base_uri)
    record = None if record_id is None else await session.get(Record, record_id)
    if record is None or record.version < 1:
        raise not_found()
    bind_log_context(record_id=record_id)
    merged_location = ""
    if record.merged_into is not None:
        merged_location = record_uri(record.merged_into, base_uri=settings.base_uri) + TIMEMAP_PATH
    check_status(record, merged_location)
    every = await mementos(session, record)
    return Response(link_format_timemap(record.uri, every), media_type=LINK_FORMAT_MEDIA_TYPE)


@router.get(
    "/{record_uuid}/node/{node_id}",
    response_class=Response,
    status_code=status.HTTP_303_SEE_OTHER,
    responses={
        status.HTTP_303_SEE_OTHER: {"description": "See the record that owns the node"},
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
    },
)
async def dereference_node(
    record_uuid: str,
    node_id: str,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    """Redirect (303) an internal or derived node IRI to the record that owns it."""
    base = settings.base_uri
    record_id = record_id_from_uri(f"{base}{record_uuid}/node/{node_id}", base_uri=base)
    if record_id is None or "/" in record_uuid or "/" in node_id:
        raise not_found()
    return Response(
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"Location": record_uri(record_id, base_uri=base)},
    )
