"""What a fetched resource is, and the Linked Art it becomes (Step 2.12, spec §6.4).

``classify(url, fetched)`` reads a response ``lae.net.egress.EgressPolicy.fetch`` returned and
answers an ``Introspection``: the ``kind``, a title, and one Linked Art fragment per property
the resource can be added to, with the one a drop on the record header suggests:

- ``iiif_manifest`` (JSON whose ``@context`` is IIIF Presentation 2 or 3, of type Manifest):
  ``subject_of`` (suggested) → ``LinguisticObject`` → ``digitally_carried_by`` →
  ``DigitalObject`` that ``conforms_to`` the Presentation API context, ``format``
  ``application/ld+json``, its ``access_point`` the Manifest and its label as a ``Name``; or
  ``representation`` → ``VisualItem`` → ``digitally_shown_by`` → that ``DigitalObject`` (the
  Public Reader shows either, ``lae.reader.iiif``).
- ``iiif_image`` (an Image API 2 or 3 ``info.json``): ``representation`` → ``VisualItem`` →
  ``digitally_shown_by`` → ``DigitalObject`` (Digital Image, aat:300215302; ``image/jpeg``; the
  full image as ``access_point``), ``digitally_available_via`` a ``DigitalService`` that
  ``conforms_to`` ``http://iiif.io/api/image`` with the service as ``access_point``.
- ``image`` (``image/*``): ``representation`` → ``VisualItem`` → ``digitally_shown_by`` →
  ``DigitalObject`` (Digital Image, the media type as ``format``, the URL as ``access_point``).
- ``html``: ``subject_of`` → ``LinguisticObject`` → ``digitally_carried_by`` → ``DigitalObject``
  (Web Page, aat:300264578; ``text/html``; the page as ``access_point``; the page's title, from
  OpenGraph, ``<title>`` or embedded JSON-LD, as a ``Name``).
- ``linked_data`` (JSON-LD, or an RDF media type): ``equivalent`` (suggested) ``{id}``, plus the
  Linked Art class found in the document (``reference_type``) for a typed reference, and
  ``subject_of`` as for any web resource.
- ``unknown``: ``subject_of`` with the URL and, if known, its media type.

The type, title and name sit on the ``DigitalObject``, where the editor's ``digital_object``
widget edits them and where Yale's records put them; the Value Set ``vocab:digital_types`` is
bound there. No fragment has an ``id`` (internal node IRIs are minted when it is added) or a
``_label``. Remote JSON-LD is read as plain JSON (no context is fetched); RDF in other syntaxes
is parsed with pyoxigraph only to find the resource's ``rdf:type`` and label, and RDF/XML with a
DTD is not parsed at all.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final, Literal
from urllib.parse import urlsplit

import orjson
import pyoxigraph

from lae.introspect.html import clean, scrape
from lae.net.egress import Fetched
from lae.rdf.context import load_context
from lae.rdf.serialize import context_prefixes

Kind = Literal["iiif_manifest", "iiif_image", "image", "html", "linked_data", "unknown"]
Target = Literal["representation", "subject_of", "equivalent"]

AAT: Final = "http://vocab.getty.edu/aat/"
DIGITAL_IMAGE: Final = {"id": f"{AAT}300215302", "type": "Type"}
WEB_PAGE: Final = {"id": f"{AAT}300264578", "type": "Type"}
IMAGE_API: Final = "http://iiif.io/api/image"

PRESENTATION_CONTEXT: Final = re.compile(
    r"^https?://iiif\.io/api/presentation/([23])/context\.json$"
)
IMAGE_CONTEXT: Final = re.compile(r"^https?://iiif\.io/api/image/([23])/context\.json$")
IMAGE_PROTOCOL: Final = "http://iiif.io/api/image"

JSON_TYPES: Final = frozenset({"application/json", "application/ld+json", "text/json"})
HTML_TYPES: Final = frozenset({"text/html", "application/xhtml+xml"})
RDF_FORMATS: Final[Mapping[str, pyoxigraph.RdfFormat]] = {
    "text/turtle": pyoxigraph.RdfFormat.TURTLE,
    "application/x-turtle": pyoxigraph.RdfFormat.TURTLE,
    "application/n-triples": pyoxigraph.RdfFormat.N_TRIPLES,
    "application/n-quads": pyoxigraph.RdfFormat.N_QUADS,
    "application/trig": pyoxigraph.RdfFormat.TRIG,
    "text/n3": pyoxigraph.RdfFormat.N3,
    "application/rdf+xml": pyoxigraph.RdfFormat.RDF_XML,
}

RDF_TYPE: Final = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
LABEL_PREDICATES: Final = (
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://schema.org/name",
    "https://schema.org/name",
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2004/02/skos/core#altLabel",
)
LABEL_KEYS: Final = ("_label", "label", "name", "prefLabel", "skos:prefLabel", "rdfs:label")


@dataclass
class Introspection:
    """The answer of ``POST /api/introspect`` before it is serialized."""

    kind: Kind
    url: str
    final_url: str
    content_type: str | None
    title: str | None = None
    suggested: Target | None = None
    fragments: dict[str, dict[str, Any]] = field(default_factory=dict)
    reference_type: str | None = None


# ------------------------------------------------------------------------------------------
# Fragments
# ------------------------------------------------------------------------------------------


def reference(uri: str, record_type: str) -> dict[str, Any]:
    """``{id, type}``."""
    return {"id": uri, "type": record_type}


def digital_object(
    access_point: str,
    *,
    format_: str | None = None,
    classified_as: dict[str, str] | None = None,
    conforms_to: str | None = None,
    title: str | None = None,
    available_via: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A ``DigitalObject`` with the given web address, type, media type, standard and title."""
    node: dict[str, Any] = {"type": "DigitalObject"}
    if classified_as is not None:
        node["classified_as"] = [dict(classified_as)]
    if title:
        node["identified_by"] = [{"type": "Name", "content": title}]
    if format_:
        node["format"] = format_
    if conforms_to is not None:
        node["conforms_to"] = [reference(conforms_to, "InformationObject")]
    node["access_point"] = [reference(access_point, "DigitalObject")]
    if available_via is not None:
        node["digitally_available_via"] = [available_via]
    return node


def as_representation(node: dict[str, Any]) -> dict[str, Any]:
    """``representation`` entry: a ``VisualItem`` ``digitally_shown_by`` the digital object."""
    return {"type": "VisualItem", "digitally_shown_by": [node]}


def as_subject_of(node: dict[str, Any]) -> dict[str, Any]:
    """``subject_of`` entry: a ``LinguisticObject`` ``digitally_carried_by`` the object."""
    return {"type": "LinguisticObject", "digitally_carried_by": [node]}


# ------------------------------------------------------------------------------------------
# JSON
# ------------------------------------------------------------------------------------------


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _contexts(document: Mapping[str, Any]) -> list[str]:
    return [value for value in _as_list(document.get("@context")) if isinstance(value, str)]


def _types(document: Mapping[str, Any]) -> list[str]:
    raw = _as_list(document.get("type")) + _as_list(document.get("@type"))
    return [value for value in raw if isinstance(value, str)]


_HTTP_IRI: Final = re.compile(r"https?://[^\s<>\"{}|\\^`\x00-\x20\x7f]+")
MAX_IRI_LENGTH: Final = 2048
MAX_LABEL_DEPTH: Final = 8


def _http(value: Any) -> str | None:
    """``value`` if it is an ``http(s)`` IRI: no space, control or other character no IRI has."""
    if isinstance(value, str) and len(value) <= MAX_IRI_LENGTH and _HTTP_IRI.fullmatch(value):
        return value
    return None


def _host(url: str) -> str | None:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host.lower().rstrip(".") if host else None


def _document_id(document: Mapping[str, Any], *sources: str) -> str | None:
    """The document's own ``id``, if it is on the host the document was fetched from.

    The ``id`` is remote data: a document served by one host may claim any IRI, another
    authority's or this instance's own. It replaces the URL the user gave (as ``equivalent``,
    as an access point) only when its host is that of one of ``sources`` (the URL as asked and
    where the redirects ended); otherwise the caller falls back to the URL.
    """
    found = _http(document.get("id")) or _http(document.get("@id"))
    if found is None:
        return None
    hosts = {_host(source) for source in sources} - {None}
    return found if _host(found) in hosts else None


def language_map_text(value: Any, depth: int = 0) -> str | None:
    """A IIIF label: a v3 language map (``en``, then ``none``, then any), or a v2 string."""
    if isinstance(value, str):
        return clean(value) or None
    if depth >= MAX_LABEL_DEPTH:  # remote JSON may nest a thousand lists deep
        return None
    if isinstance(value, dict):
        if "@value" in value:
            return language_map_text(value["@value"], depth + 1)
        for key in ("en", "none", *value.keys()):
            texts = [text for text in _as_list(value.get(key)) if isinstance(text, str)]
            if texts:
                return clean(texts[0]) or None
        return None
    if isinstance(value, list):
        for item in value:
            text = language_map_text(item, depth + 1)
            if text:
                return text
    return None


def presentation_version(document: Mapping[str, Any]) -> str | None:
    """``"2"`` or ``"3"`` for a IIIF Presentation Manifest, else ``None``."""
    for context in _contexts(document):
        match = PRESENTATION_CONTEXT.match(context)
        if match and {"Manifest", "sc:Manifest"} & set(_types(document)):
            return match.group(1)
    return None


def image_version(document: Mapping[str, Any], url: str) -> str | None:
    """``"2"`` or ``"3"`` for a IIIF Image API ``info.json``, else ``None``."""
    for context in _contexts(document):
        match = IMAGE_CONTEXT.match(context)
        if match:
            return match.group(1)
    if document.get("protocol") == IMAGE_PROTOCOL:
        return "2"
    sized = isinstance(document.get("width"), int) and isinstance(document.get("height"), int)
    if url.split("?")[0].endswith("/info.json") and sized and "profile" in document:
        return "2"
    return None


def _manifest(
    url: str, document: Mapping[str, Any], version: str, fetched: Fetched
) -> Introspection:
    manifest_id = _document_id(document, url, fetched.url) or url
    title = language_map_text(document.get("label"))
    node = digital_object(
        manifest_id,
        format_="application/ld+json",
        conforms_to=f"http://iiif.io/api/presentation/{version}/context.json",
        title=title,
    )
    return Introspection(
        kind="iiif_manifest",
        url=url,
        final_url=fetched.url,
        content_type=fetched.content_type or None,
        title=title,
        suggested="subject_of",
        fragments={"subject_of": as_subject_of(node), "representation": as_representation(node)},
    )


def _image_service(
    url: str, document: Mapping[str, Any], version: str, fetched: Fetched
) -> Introspection:
    service = _document_id(document, url, fetched.url) or url.split("?")[0].split("#")[0]
    service = service.removesuffix("/info.json").rstrip("/")
    size = "max" if version == "3" else "full"
    profile = f'application/ld+json;profile="http://iiif.io/api/image/{version}/context.json"'
    node = digital_object(
        f"{service}/full/{size}/0/default.jpg",
        format_="image/jpeg",
        classified_as=DIGITAL_IMAGE,
        available_via={
            "type": "DigitalService",
            "access_point": [reference(service, "DigitalObject")],
            "conforms_to": [reference(IMAGE_API, "InformationObject")],
            "format": profile,
        },
    )
    return Introspection(
        kind="iiif_image",
        url=url,
        final_url=fetched.url,
        content_type=fetched.content_type or None,
        suggested="representation",
        fragments={"representation": as_representation(node)},
    )


# ------------------------------------------------------------------------------------------
# Linked data
# ------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def class_iris() -> dict[str, str]:
    """Linked Art class name by class IRI, from the pinned ``@context`` (v1)."""
    context = load_context(1)
    terms = context.get("@context", context)
    prefixes = context_prefixes(1)
    classes: dict[str, str] = {}
    for name, value in terms.items():
        if not name[:1].isupper():
            continue
        iri = value.get("@id") if isinstance(value, dict) else value
        if not isinstance(iri, str):
            continue
        prefix, _, local = iri.partition(":")
        expanded = prefixes[prefix] + local if prefix in prefixes else iri
        classes[expanded] = name
    return classes


def linked_art_class(types: Iterable[str]) -> str | None:
    """The first Linked Art class among ``types`` (class names or IRIs), else ``None``."""
    names = set(class_iris().values())
    for value in types:
        if value in names:
            return value
        mapped = class_iris().get(value)
        if mapped is not None:
            return mapped
    return None


def _jsonld_label(document: Mapping[str, Any]) -> str | None:
    for key in LABEL_KEYS:
        text = language_map_text(document.get(key))
        if text:
            return text
    return None


def _has_dtd(body: bytes) -> bool:
    """Whether an XML body declares a DTD or an entity anywhere, or is not plain UTF-8/ASCII.

    The whole body is searched: a ``<!DOCTYPE`` may follow any amount of white space or
    comments, and a billion-laughs DTD behind 64 kB of padding expands to gigabytes. A body
    with NUL bytes (UTF-16, UTF-32) could hide the markers from this search, so it is refused.
    """
    lowered = body.lower()
    return b"<!doctype" in lowered or b"<!entity" in lowered or b"\x00" in body


def _rdf_facts(
    body: bytes, rdf_format: pyoxigraph.RdfFormat, subjects: set[str], base: str
) -> tuple[str | None, str | None]:
    """``(Linked Art class, label)`` of the first of ``subjects`` the RDF describes."""
    if rdf_format == pyoxigraph.RdfFormat.RDF_XML and _has_dtd(body):
        return None, None  # no DTDs, hence no entity expansion
    types: list[str] = []
    labels: list[str] = []
    try:
        for quad in pyoxigraph.parse(body, rdf_format, base_iri=base, lenient=True):
            subject = quad.subject
            if not isinstance(subject, pyoxigraph.NamedNode) or subject.value not in subjects:
                continue
            predicate = quad.predicate.value
            obj = quad.object
            if predicate == RDF_TYPE and isinstance(obj, pyoxigraph.NamedNode):
                types.append(obj.value)
            elif predicate in LABEL_PREDICATES and isinstance(obj, pyoxigraph.Literal):
                if obj.language in (None, "en") or not labels:
                    labels.insert(0 if obj.language == "en" else len(labels), obj.value)
    except (SyntaxError, ValueError, OSError, RecursionError):
        return None, None
    return linked_art_class(types), (clean(labels[0]) if labels else None)


def _linked_data(
    url: str,
    fetched: Fetched,
    *,
    document: Mapping[str, Any] | None = None,
    rdf_format: pyoxigraph.RdfFormat | None = None,
) -> Introspection:
    identifier = url
    record_type: str | None = None
    title: str | None = None
    if document is not None:
        identifier = _document_id(document, url, fetched.url) or url
        record_type = linked_art_class(_types(document))
        title = _jsonld_label(document)
    elif rdf_format is not None:
        subjects = {url, url.split("#")[0], fetched.url}
        record_type, title = _rdf_facts(fetched.content, rdf_format, subjects, fetched.url)
    return Introspection(
        kind="linked_data",
        url=url,
        final_url=fetched.url,
        content_type=fetched.content_type or None,
        title=title,
        suggested="equivalent",
        fragments={
            "equivalent": {"id": identifier},
            "subject_of": as_subject_of(
                digital_object(url, format_=fetched.content_type or None, title=title)
            ),
        },
        reference_type=record_type,
    )


# ------------------------------------------------------------------------------------------
# Classification
# ------------------------------------------------------------------------------------------


def _json_document(fetched: Fetched) -> dict[str, Any] | None:
    content_type = fetched.content_type
    looks_json = content_type in JSON_TYPES or content_type.endswith("+json")
    sniff = content_type in ("", "text/plain", "application/octet-stream")
    if not looks_json and not (sniff and fetched.content.lstrip()[:1] == b"{"):
        return None
    try:
        document = orjson.loads(fetched.content)
    except orjson.JSONDecodeError:
        return None
    return document if isinstance(document, dict) else None


def classify(url: str, fetched: Fetched) -> Introspection:
    """Classify a fetched resource and build its fragments (see the module docstring)."""
    content_type = fetched.content_type
    if content_type.startswith("image/"):
        node = digital_object(url, format_=content_type, classified_as=DIGITAL_IMAGE)
        return Introspection(
            kind="image",
            url=url,
            final_url=fetched.url,
            content_type=content_type,
            suggested="representation",
            fragments={"representation": as_representation(node)},
        )
    document = _json_document(fetched)
    if document is not None:
        version = presentation_version(document)
        if version is not None:
            return _manifest(url, document, version, fetched)
        version = image_version(document, url)
        if version is not None:
            return _image_service(url, document, version, fetched)
        if "@context" in document or content_type == "application/ld+json":
            return _linked_data(url, fetched, document=document)
    if content_type in HTML_TYPES:
        page = scrape(fetched.content, fetched.headers.get("content-type", ""))
        title = page.best_title
        node = digital_object(url, format_="text/html", classified_as=WEB_PAGE, title=title)
        return Introspection(
            kind="html",
            url=url,
            final_url=fetched.url,
            content_type=content_type,
            title=title,
            suggested="subject_of",
            fragments={"subject_of": as_subject_of(node)},
        )
    if content_type in RDF_FORMATS:
        return _linked_data(url, fetched, rdf_format=RDF_FORMATS[content_type])
    return Introspection(
        kind="unknown",
        url=url,
        final_url=fetched.url,
        content_type=content_type or None,
        suggested="subject_of",
        fragments={"subject_of": as_subject_of(digital_object(url, format_=content_type or None))},
    )
