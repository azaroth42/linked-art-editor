"""``POST /api/introspect`` (Phase 2 Step 2.12): the Resource Introspection Proxy endpoint.

The application's egress policy is replaced by one whose DNS and network are the recording fakes
of ``tests/net/test_egress.py``; the bodies are the recorded fixtures of ``tests/introspect``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from lae.api.introspect import EGRESS_POLICY_STATE, get_egress_policy
from lae.introspect.service import INTRO_CODES
from lae.net.egress import NET_CODES, EgressPolicy
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served
from tests.net.test_egress import PUBLIC, Network, http_response, policy, redirect

FIXTURES = Path(__file__).parents[1] / "introspect" / "fixtures"
ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"


def use_network(served: Served, network: Network) -> None:
    served.app.dependency_overrides[get_egress_policy] = lambda: policy(network=network)


async def test_image_url(served: Served, db_engine: AsyncEngine) -> None:
    network = Network({PUBLIC: [http_response(headers={"Content-Type": "image/jpeg"}, body=b"")]})
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(
        "/api/introspect", json={"url": "https://public.test/painting.jpg"}, headers=editor
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "image"
    assert body["suggested"] == "representation"
    assert body["fragments"]["representation"] == {
        "type": "VisualItem",
        "digitally_shown_by": [
            {
                "type": "DigitalObject",
                "classified_as": [{"id": "http://vocab.getty.edu/aat/300215302", "type": "Type"}],
                "format": "image/jpeg",
                "access_point": [
                    {"id": "https://public.test/painting.jpg", "type": "DigitalObject"}
                ],
            }
        ],
    }
    assert network.connects == [(PUBLIC, 443)]


async def test_manifest_url(served: Served, db_engine: AsyncEngine) -> None:
    manifest = (FIXTURES / "manifest-v3.json").read_bytes()
    json_type = {"Content-Type": "application/ld+json"}
    network = Network(
        {
            PUBLIC: [
                http_response(headers=json_type, body=b""),
                http_response(headers=json_type, body=manifest),
            ]
        }
    )
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(
        "/api/introspect", json={"url": "https://public.test/manifest.json"}, headers=editor
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "iiif_manifest"
    assert body["suggested"] == "subject_of"
    assert set(body["fragments"]) == {"subject_of", "representation"}
    assert body["title"] == "Picture of Göttingen taken during the 2019 IIIF Conference"


async def test_blocked_address_is_422_without_the_address(
    served: Served, db_engine: AsyncEngine
) -> None:
    network = Network({})
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(
        "/api/introspect", json={"url": "http://localhost:8000/internal/"}, headers=editor
    )
    assert response.status_code == 422
    assert response.json()["code"] == "LAE-NET-003"
    assert response.json()["params"] == {"host": "localhost"}
    assert "127.0.0.1" not in response.text
    assert network.connects == []


async def test_redirect_to_metadata_is_refused(served: Served, db_engine: AsyncEngine) -> None:
    network = Network({PUBLIC: [redirect("http://169.254.169.254/latest/meta-data/")] * 2})
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(
        "/api/introspect", json={"url": "http://public.test/"}, headers=editor
    )
    assert (response.status_code, response.json()["code"]) == (422, "LAE-NET-003")


async def test_scheme_and_remote_errors(served: Served, db_engine: AsyncEngine) -> None:
    network = Network({PUBLIC: [http_response(404, b""), http_response(404, b"")]})
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    scheme = await served.client.post(
        "/api/introspect", json={"url": "file:///etc/passwd"}, headers=editor
    )
    assert (scheme.status_code, scheme.json()["code"]) == (422, "LAE-NET-001")
    missing = await served.client.post(
        "/api/introspect", json={"url": "http://public.test/gone"}, headers=editor
    )
    assert (missing.status_code, missing.json()["code"]) == (502, "LAE-INTRO-001")
    assert missing.json()["params"] == {"status": 404}
    unreachable = await served.client.post(
        "/api/introspect", json={"url": "http://other.test/"}, headers=editor
    )
    assert (unreachable.status_code, unreachable.json()["code"]) == (502, "LAE-NET-010")


async def test_hostile_page_and_foreign_id_through_the_endpoint(
    served: Served, db_engine: AsyncEngine
) -> None:
    """Review of Step 2.12: a page that hung the worker thread for minutes, an HTML charset that
    raised (500), and linked data naming this instance's own record as its ``id``."""
    hostile = b"<title>Seen</title>" + b"<!--" * 250_000
    html_type = {"Content-Type": "text/html; charset=zlib"}
    foreign = json.dumps(
        {
            "@context": "https://linked.art/ns/v1/linked-art.json",
            "id": "https://data.test/id/0190e000-0000-7000-8000-000000000001",
            "type": "Person",
            "_label": "Somebody",
        }
    ).encode()
    json_type = {"Content-Type": "application/ld+json"}
    network = Network(
        {
            PUBLIC: [
                http_response(headers=html_type, body=b""),
                http_response(headers=html_type, body=hostile),
                http_response(headers=json_type, body=b""),
                http_response(headers=json_type, body=foreign),
            ]
        }
    )
    use_network(served, network)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    started = time.monotonic()
    page = await served.client.post(
        "/api/introspect", json={"url": " https://public.test/page "}, headers=editor
    )
    assert time.monotonic() - started < 5
    assert page.status_code == 200, page.text
    assert (page.json()["kind"], page.json()["title"]) == ("html", "Seen")
    assert page.json()["url"] == "https://public.test/page"  # stripped, as it was fetched
    data = await served.client.post(
        "/api/introspect", json={"url": "https://public.test/person/1"}, headers=editor
    )
    assert data.status_code == 200, data.text
    assert data.json()["fragments"]["equivalent"] == {"id": "https://public.test/person/1"}
    assert "data.test" not in data.text


async def test_needs_edit_draft(served: Served, db_engine: AsyncEngine) -> None:
    use_network(served, Network({}))
    viewer = await auth_headers(db_engine, "Viewer")
    refused = await served.client.post(
        "/api/introspect", json={"url": "https://public.test/"}, headers=viewer
    )
    assert (refused.status_code, refused.json()["code"]) == (403, "LAE-AUTH-001")
    unsigned = await served.client.post("/api/introspect", json={"url": "https://public.test/"})
    assert unsigned.status_code == 401


async def test_the_application_policy_comes_from_the_settings(served: Served) -> None:
    built = getattr(served.app.state, EGRESS_POLICY_STATE)
    assert isinstance(built, EgressPolicy)
    assert built.network is None  # the real network, through PinnedBackend


def test_every_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text(encoding="utf-8"))
    assert {key for key in messages if key.startswith("LAE-NET-")} == set(NET_CODES)
    assert {key for key in messages if key.startswith("LAE-INTRO-")} == set(INTRO_CODES)
