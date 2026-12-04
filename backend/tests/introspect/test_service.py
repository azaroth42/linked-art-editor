"""``introspect``: ``HEAD`` then a bounded ``GET`` through the egress policy (Step 2.12).

The network is the recording backend of ``tests/net/test_egress.py``: canned HTTP/1.1 answers
per connected address, recorded fixtures as bodies.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lae.introspect.service import REMOTE_ERROR, IntrospectionError, introspect
from lae.net.egress import ADDRESS_BLOCKED, MAX_BYTES, EgressError
from tests.net.test_egress import PUBLIC, Network, http_response, policy, redirect

FIXTURES = Path(__file__).parent / "fixtures"


def methods(network: Network) -> list[str]:
    return [chunk.split(b" ", 1)[0].decode() for chunk in network.written if b"HTTP/1.1" in chunk]


async def test_image_needs_only_head() -> None:
    network = Network({PUBLIC: [http_response(headers={"Content-Type": "image/jpeg"}, body=b"")]})
    result = await introspect("http://public.test/a.jpg", policy(network=network))
    assert result.kind == "image"
    assert methods(network) == ["HEAD"]


async def test_head_then_get() -> None:
    page = (FIXTURES / "page.html").read_bytes()
    html = {"Content-Type": "text/html; charset=utf-8"}
    network = Network(
        {PUBLIC: [http_response(headers=html, body=b""), http_response(headers=html, body=page)]}
    )
    result = await introspect("http://public.test/page", policy(network=network))
    assert result.kind == "html"
    assert result.title == "The Exhibition of the Royal Academy of Painting, 1771"
    assert methods(network) == ["HEAD", "GET"]
    assert "Accept: application/ld+json" in network.request_head


async def test_head_refused_by_the_server_falls_back_to_get() -> None:
    manifest = (FIXTURES / "manifest-v3.json").read_bytes()
    network = Network(
        {
            PUBLIC: [
                http_response(405, b""),
                http_response(headers={"Content-Type": "application/ld+json"}, body=manifest),
            ]
        }
    )
    result = await introspect("http://public.test/manifest", policy(network=network))
    assert result.kind == "iiif_manifest"


async def test_large_image_body_is_not_read() -> None:
    big = {"Content-Type": "image/tiff", "Content-Length": str(10 * MAX_BYTES)}
    network = Network({PUBLIC: [http_response(405, b""), http_response(headers=big, body=b"")]})
    result = await introspect("http://public.test/huge.tif", policy(network=network))
    assert result.kind == "image"
    assert result.fragments["representation"]["digitally_shown_by"][0]["format"] == "image/tiff"


async def test_error_status() -> None:
    network = Network({PUBLIC: [http_response(404, b""), http_response(404, b"gone")]})
    with pytest.raises(IntrospectionError) as raised:
        await introspect("http://public.test/missing", policy(network=network))
    assert (raised.value.code, raised.value.params) == (REMOTE_ERROR, {"status": 404})


async def test_policy_refusal_stops_before_any_get() -> None:
    network = Network({PUBLIC: [redirect("http://169.254.169.254/latest/meta-data/")]})
    with pytest.raises(EgressError) as raised:
        await introspect("http://public.test/", policy(network=network))
    assert raised.value.code == ADDRESS_BLOCKED
    assert methods(network) == ["HEAD"]


async def test_blocked_url_is_never_connected() -> None:
    network = Network({})
    with pytest.raises(EgressError) as raised:
        await introspect("http://169.254.169.254/", policy(network=network))
    assert raised.value.code == ADDRESS_BLOCKED
    assert network.connects == []
