"""Every outbound ``httpx`` client of ``lae`` is built in ``lae.net`` (Step 2.12, ADR-0054).

A client constructed elsewhere could fetch a user-supplied URL without the SSRF policy. Internal
services use ``lae.net.internal``; user-supplied URLs use ``lae.net.egress``. The only other
clients are the ones Authlib builds for the configured identity providers (``lae.auth``), the
documented exemption, which this test does not see because they are not constructed by name.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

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


# The line pattern above misses ``import httpx as hx; hx.AsyncClient(…)``, a parenthesized
# ``from httpx import (\n AsyncClient)``, ``factory = httpx.AsyncClient`` and other HTTP libraries
# (review of Step 2.12). This reads the syntax tree instead.

CLIENT_NAMES = frozenset(
    {
        "AsyncClient",
        "Client",
        "AsyncHTTPTransport",
        "HTTPTransport",
        "get",
        "post",
        "put",
        "patch",
        "delete",
        "head",
        "options",
        "request",
        "stream",
    }
)
OTHER_HTTP_MODULES = frozenset(
    {"httpcore", "aiohttp", "requests", "urllib3", "urllib.request", "http.client", "websockets"}
)


def _annotations(tree: ast.AST) -> set[int]:
    """Ids of the nodes inside annotations: naming ``httpx.AsyncClient`` as a type is fine."""
    inside: set[int] = set()
    for node in ast.walk(tree):
        found: list[ast.expr | None] = []
        if isinstance(node, ast.arg):
            found.append(node.annotation)
        elif isinstance(node, ast.AnnAssign):
            found.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.append(node.returns)
        for annotation in found:
            if annotation is not None:
                inside.update(id(child) for child in ast.walk(annotation))
    return inside


def raw_client_uses(source: str) -> list[tuple[int, str]]:
    """``(line, what)`` for every way ``source`` could build an HTTP client of its own."""
    tree = ast.parse(source)
    annotations = _annotations(tree)
    aliases: set[str] = set()
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                if name.name == "httpx":
                    aliases.add(name.asname or "httpx")
                elif name.name in OTHER_HTTP_MODULES or name.name.split(".")[0] in (
                    OTHER_HTTP_MODULES
                ):
                    found.append((node.lineno, f"import {name.name}"))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
            if node.module == "httpx":
                found.extend(
                    (node.lineno, f"from httpx import {name.name}")
                    for name in node.names
                    if name.name in CLIENT_NAMES or name.name == "*"
                )
            elif node.module in OTHER_HTTP_MODULES or node.module.split(".")[0] in (
                OTHER_HTTP_MODULES
            ):
                found.append((node.lineno, f"from {node.module} import …"))
            elif node.module == "urllib":
                found.extend(
                    (node.lineno, "from urllib import request")
                    for name in node.names
                    if name.name == "request"
                )
            elif node.module == "http":
                found.extend(
                    (node.lineno, "from http import client")
                    for name in node.names
                    if name.name == "client"
                )
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
            and node.attr in CLIENT_NAMES
            and id(node) not in annotations
        ):
            found.append((node.lineno, f"{node.value.id}.{node.attr}"))
    return sorted(found)


def test_no_http_client_outside_lae_net_by_syntax_tree() -> None:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if path.is_relative_to(NET):
            continue
        for line, what in raw_client_uses(path.read_text(encoding="utf-8")):
            found.append(f"{path.relative_to(SRC.parent)}:{line}: {what}")
    assert found == []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx as hx\nclient = hx.AsyncClient()",
        "import httpx\nfactory = httpx.AsyncClient\nclient = factory()",
        "import httpx\nclient = httpx.AsyncClient (timeout=5)",
        "from httpx import (\n    AsyncClient,\n)",
        "from httpx import Client as C",
        "from httpx import *",
        "import httpx\nhttpx.get(url)",
        "import httpx\nt = httpx.AsyncHTTPTransport()",
        "import httpcore",
        "import aiohttp",
        "import requests",
        "import urllib3",
        "import urllib.request",
        "from urllib import request",
        "from urllib.request import urlopen",
        "import http.client",
        "from http import client",
    ],
)
def test_the_syntax_tree_check_catches_what_the_pattern_misses(source: str) -> None:
    assert raw_client_uses(source) != []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\ndef f(http: httpx.AsyncClient) -> httpx.Client: ...",
        "import httpx\nclient: httpx.AsyncClient | None = None",
        "import httpx\ntry:\n    pass\nexcept httpx.HTTPError:\n    pass",
        "import httpx\nx = httpx.Response(200)\ny = httpx.URL('http://a/')",
        "from httpx import HTTPError, Response",
        "from urllib.parse import urlsplit",
        "from http import HTTPStatus",
        "client.get(url)",
    ],
)
def test_the_syntax_tree_check_allows_types_and_errors(source: str) -> None:
    assert raw_client_uses(source) == []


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
