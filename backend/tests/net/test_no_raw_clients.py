"""Every outbound ``httpx`` client of ``lae`` is built in ``lae.net`` (Step 2.12, ADR-0054).

A client constructed elsewhere could fetch a user-supplied URL without the SSRF policy. Internal
services use ``lae.net.internal``; user-supplied URLs use ``lae.net.egress``. The only other
clients are the ones Authlib builds for the configured identity providers (``lae.auth``), the
documented exemption, which this test does not see because they are not constructed by name.
"""

from __future__ import annotations

import re
from pathlib import Path

import lae

SRC = Path(lae.__file__).resolve().parent
NET = SRC / "net"

RAW_CLIENT = re.compile(
    r"\bhttpx\.(?:AsyncClient|Client|AsyncHTTPTransport|HTTPTransport)\("
    r"|\bhttpx\.(?:get|post|put|patch|delete|head|options|request|stream)\("
    r"|\bfrom\s+httpx\s+import\b[^\n]*\b(?:AsyncClient|Client|get|post|request|stream)\b"
    r"|\b(?:urllib\.request\.urlopen|urlopen|aiohttp\.ClientSession|requests\.(?:get|post))\("
)


def offending_lines() -> list[str]:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if path.is_relative_to(NET):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if RAW_CLIENT.search(line):
                found.append(f"{path.relative_to(SRC.parent)}:{number}: {line.strip()}")
    return found


def test_no_http_client_outside_lae_net() -> None:
    assert offending_lines() == []


def test_the_pattern_catches_what_it_should() -> None:
    for line in (
        "client = httpx.AsyncClient(timeout=5)",
        "with httpx.Client() as c:",
        "httpx.get(url)",
        "await httpx.AsyncClient().get(url)",
        "from httpx import AsyncClient",
        "urllib.request.urlopen(url)",
    ):
        assert RAW_CLIENT.search(line), line
    for line in (
        "client: httpx.AsyncClient | None = None",
        "def f(http: httpx.AsyncClient) -> None:",
        "except httpx.HTTPError:",
    ):
        assert not RAW_CLIENT.search(line), line


def test_lae_net_builds_the_clients() -> None:
    sources = "".join(path.read_text(encoding="utf-8") for path in NET.glob("*.py"))
    assert "httpx.AsyncClient(" in sources
    assert sources.count("trust_env=False") >= 3


async def test_internal_clients_ignore_the_proxy_environment() -> None:
    from lae.net.internal import internal_client, internal_sync_client

    async with internal_client(timeout=1) as client:
        assert client._trust_env is False  # noqa: SLF001
    with internal_sync_client(timeout=1) as sync_client:
        assert sync_client._trust_env is False  # noqa: SLF001
