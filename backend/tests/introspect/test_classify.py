"""Classifying fetched resources and the Linked Art they become (Step 2.12, spec §6.4).

Every case uses a recorded fixture from ``fixtures/`` (no network). The fragments are checked
against the Linked Art JSON Schema and the Python rules by adding each to a record.
"""

from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from lae.introspect.classify import DIGITAL_IMAGE, WEB_PAGE, Introspection, classify
from lae.introspect.html import MAX_TAGS, scrape
from lae.net.egress import Fetched
from lae.validation import validate_rules, validate_schema

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://example.org/resource"


def fetched(name: str, content_type: str, *, url: str = URL) -> Fetched:
    body = (FIXTURES / name).read_bytes() if name else b""
    return Fetched(
        url=url, status=200, headers=httpx.Headers({"content-type": content_type}), content=body
    )


def run(name: str, content_type: str, *, url: str = URL) -> Introspection:
    return classify(url, fetched(name, content_type, url=url))


def digital_object_of(fragment: dict[str, Any]) -> dict[str, Any]:
    carrier = fragment.get("digitally_shown_by") or fragment["digitally_carried_by"]
    node: dict[str, Any] = carrier[0]
    return node


def assert_valid_in_a_record(result: Introspection) -> None:
    """Each fragment, added to a HumanMadeObject, passes the JSON Schema and the rules."""
    for target, fragment in result.fragments.items():
        record: dict[str, Any] = {
            "@context": "https://linked.art/ns/v1/linked-art.json",
            "id": "https://data.test/id/0190e000-0000-7000-8000-000000000001",
            "type": "HumanMadeObject",
            "_label": "Object",
        }
        if target == "equivalent":
            record["equivalent"] = [{**fragment, "type": "HumanMadeObject"}]
        else:
            record[target] = [copy.deepcopy(fragment)]
        assert validate_schema(record) == [], (target, fragment)
        assert validate_rules(record) == [], (target, fragment)
        assert "id" not in fragment or target == "equivalent"
        assert "_label" not in str(fragment)


def test_iiif_manifest_v3() -> None:
    result = run("manifest-v3.json", "application/ld+json")
    assert result.kind == "iiif_manifest"
    assert result.suggested == "subject_of"
    assert result.title == "Picture of Göttingen taken during the 2019 IIIF Conference"
    node = digital_object_of(result.fragments["subject_of"])
    assert node["access_point"] == [
        {
            "id": "https://iiif.io/api/cookbook/recipe/0005-image-service/manifest.json",
            "type": "DigitalObject",
        }
    ]
    assert node["conforms_to"] == [
        {"id": "http://iiif.io/api/presentation/3/context.json", "type": "InformationObject"}
    ]
    assert node["format"] == "application/ld+json"
    assert node["identified_by"] == [{"type": "Name", "content": result.title}]
    assert result.fragments["subject_of"]["type"] == "LinguisticObject"
    assert result.fragments["representation"]["type"] == "VisualItem"
    assert_valid_in_a_record(result)


def test_iiif_manifest_v2_served_as_plain_json() -> None:
    result = run("manifest-v2.json", "application/json")
    assert result.kind == "iiif_manifest"
    node = digital_object_of(result.fragments["subject_of"])
    assert node["access_point"][0]["id"] == "https://manifests.example.org/v2/obj/45567"
    assert node["conforms_to"][0]["id"] == "http://iiif.io/api/presentation/2/context.json"
    assert result.title == 'IIIF v2 manifest for "The Exhibition of the Royal Academy"'
    assert_valid_in_a_record(result)


def test_iiif_collection_is_not_a_manifest() -> None:
    assert run("collection-v3.json", "application/ld+json").kind == "linked_data"


@pytest.mark.parametrize(
    ("name", "service", "size"),
    [
        (
            "info-v3.json",
            "https://iiif.io/api/image/3.0/example/reference/"
            "918ecd18c2592080851777620de9bcb5-gottingen",
            "max",
        ),
        ("info-v2.json", "https://ids.example.edu/ids/iiif/47174896", "full"),
    ],
)
def test_iiif_image_service(name: str, service: str, size: str) -> None:
    result = run(name, "application/json", url=f"{service}/info.json")
    assert result.kind == "iiif_image"
    assert result.suggested == "representation"
    assert list(result.fragments) == ["representation"]
    node = digital_object_of(result.fragments["representation"])
    assert node["classified_as"] == [DIGITAL_IMAGE]
    assert node["access_point"][0]["id"] == f"{service}/full/{size}/0/default.jpg"
    via = node["digitally_available_via"][0]
    assert via["type"] == "DigitalService"
    assert via["access_point"][0]["id"] == service
    assert via["conforms_to"][0]["id"] == "http://iiif.io/api/image"
    assert_valid_in_a_record(result)


def test_image() -> None:
    result = run("image.png", "image/png")
    assert result.kind == "image"
    assert result.suggested == "representation"
    node = digital_object_of(result.fragments["representation"])
    assert node == {
        "type": "DigitalObject",
        "classified_as": [DIGITAL_IMAGE],
        "format": "image/png",
        "access_point": [{"id": URL, "type": "DigitalObject"}],
    }
    assert_valid_in_a_record(result)


def test_html_page() -> None:
    result = run("page.html", "text/html; charset=utf-8")
    assert result.kind == "html"
    assert result.suggested == "subject_of"
    assert result.title == "The Exhibition of the Royal Academy of Painting, 1771"
    node = digital_object_of(result.fragments["subject_of"])
    assert node["classified_as"] == [WEB_PAGE]
    assert node["format"] == "text/html"
    assert node["identified_by"] == [{"type": "Name", "content": result.title}]
    assert node["access_point"] == [{"id": URL, "type": "DigitalObject"}]
    assert_valid_in_a_record(result)


def test_html_scraping_executes_nothing_and_keeps_data_only() -> None:
    page = scrape((FIXTURES / "page.html").read_bytes(), "text/html")
    assert page.title == "The Exhibition of the Royal Academy | Yale Center for British Art"
    assert page.language == "en-GB"
    assert page.canonical == "https://collections.example.org/catalog/tms:45567"
    assert page.meta["og:description"] == "A painting by Charles Brandoin."
    assert page.meta["description"] == "Fallback description"
    # The script's assignment is text, never run; the broken JSON-LD block is dropped.
    assert "changed by script" not in str(page.title)
    assert page.jsonld == [
        {
            "@context": "https://schema.org",
            "@type": "VisualArtwork",
            "name": "From JSON-LD",
            "image": "http://10.0.0.1/secret",
        }
    ]


def test_html_title_fallbacks() -> None:
    assert run("page-title-only.html", "text/html").title == "Only a title & an entity"
    assert run("page-jsonld-only.html", "text/html").title == "Headline from JSON-LD"


def test_html_parse_work_is_bounded() -> None:
    hostile = b"<html><head>" + b"<b>" * (MAX_TAGS * 10) + b"<title>late</title>"
    started = time.monotonic()
    page = scrape(hostile, "text/html")
    assert time.monotonic() - started < 5
    assert page.title is None  # the parser stopped before reaching it


def test_html_charset_from_header_and_meta() -> None:
    latin = "<title>Caf\xe9</title>".encode("latin-1")
    assert scrape(latin, "text/html; charset=ISO-8859-1").title == "Café"
    meta = b'<meta charset="windows-1252"><title>Caf\xe9</title>'
    assert scrape(meta, "text/html").title == "Café"
    assert scrape(latin, "text/html; charset=nonsense").title == "Caf�"


def test_linked_art_json_ld() -> None:
    result = run("person.jsonld", 'application/ld+json; profile="https://linked.art/ns/v1/"')
    assert result.kind == "linked_data"
    assert result.suggested == "equivalent"
    assert result.reference_type == "Person"
    assert result.title == "Rembrandt van Rijn"
    assert result.fragments["equivalent"] == {"id": "https://data.example.org/person/rembrandt"}
    assert_valid_in_a_record(result)


def test_turtle() -> None:
    url = "http://vocab.example.org/aat/300033618"
    result = run("concept.ttl", "text/turtle", url=url)
    assert result.kind == "linked_data"
    assert result.reference_type == "Type"
    assert result.title == "paintings (visual works)"
    assert result.fragments["equivalent"] == {"id": url}


def test_rdf_xml_with_a_dtd_is_not_parsed() -> None:
    result = run("laughs.rdf", "application/rdf+xml", url="http://example.org/thing")
    assert result.kind == "linked_data"
    assert result.title is None
    assert result.reference_type is None


def test_unknown() -> None:
    result = run("document.pdf", "application/pdf")
    assert result.kind == "unknown"
    assert result.suggested == "subject_of"
    node = digital_object_of(result.fragments["subject_of"])
    assert node == {
        "type": "DigitalObject",
        "format": "application/pdf",
        "access_point": [{"id": URL, "type": "DigitalObject"}],
    }
    assert_valid_in_a_record(result)


def test_json_without_a_context_is_unknown() -> None:
    result = classify(
        URL,
        Fetched(URL, 200, httpx.Headers({"content-type": "application/json"}), b'{"a": 1}'),
    )
    assert result.kind == "unknown"


def test_json_sniffed_when_served_as_text() -> None:
    assert run("manifest-v3.json", "text/plain").kind == "iiif_manifest"
