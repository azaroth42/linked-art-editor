"""Introspecting a URL: ``HEAD``, then a bounded ``GET``, then ``classify`` (Step 2.12).

Both requests go through ``EgressPolicy.fetch`` (ADR-0054): every hop checked, the connection
pinned, at most 2 MiB read. ``HEAD`` gets ``HEAD_TIMEOUT_SECONDS`` and its failure (an error
status, a timeout, a refused connection) only means a ``GET`` follows; a policy refusal stops
everything. An ``image/*`` answer to ``HEAD`` is enough: no ``GET``. The ``GET`` does not read
an image body either, so a large image is never refused for its size. Classification (JSON, the
HTML scraper, RDF parsing) runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Final

import httpx

from lae.introspect.classify import Introspection, classify
from lae.net.egress import FETCH_FAILED, TIMED_OUT, EgressError, EgressPolicy, Fetched

REMOTE_ERROR: Final = "LAE-INTRO-001"
"""502: the resource answered with an HTTP error status; param ``status``."""

INTRO_CODES: Final = (REMOTE_ERROR,)
"""Every ``LAE-INTRO`` code (English text in ``frontend/public/locales/en/errors.json``)."""

HEAD_TIMEOUT_SECONDS: Final = 5.0

ACCEPT: Final = (
    "application/ld+json, application/json;q=0.9, text/turtle;q=0.8, "
    "text/html;q=0.7, image/*;q=0.6, */*;q=0.5"
)
"""Linked data first, so a URI that negotiates content answers with data, not its page."""


class IntrospectionError(Exception):
    """The resource could not be introspected; ``code`` is a ``LAE-INTRO`` code."""

    def __init__(self, code: str, params: dict[str, object]) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def _is_image(headers: httpx.Headers) -> bool:
    value: str = headers.get("content-type", "")
    return value.split(";")[0].strip().lower().startswith("image/")


async def introspect(url: str, policy: EgressPolicy) -> Introspection:
    """Fetch ``url`` under ``policy`` and classify it.

    Raise ``EgressError`` (``LAE-NET-*``) when the policy refuses it or the fetch fails, and
    ``IntrospectionError`` when it answers with an error status.
    """
    url = url.strip()  # the URL as checked and fetched is the one the fragments carry
    head_policy = dataclasses.replace(policy, timeout=min(policy.timeout, HEAD_TIMEOUT_SECONDS))
    head: Fetched | None
    try:
        head = await head_policy.fetch(url, method="HEAD", headers={"Accept": ACCEPT})
    except EgressError as exc:
        if exc.code not in (FETCH_FAILED, TIMED_OUT):
            raise
        head = None
    if head is not None and head.status < 400 and _is_image(head.headers):
        return classify(url, head)
    fetched = await policy.fetch(
        url, headers={"Accept": ACCEPT}, read_body=lambda headers: not _is_image(headers)
    )
    if fetched.status >= 400:
        raise IntrospectionError(REMOTE_ERROR, {"status": fetched.status})
    return await asyncio.to_thread(classify, url, fetched)
