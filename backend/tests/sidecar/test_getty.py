"""The Getty source adapter (``lae.sidecar.sources.getty``) with recorded responses only.

``fixtures/getty_aat_300111175.json`` is a trimmed copy of ``data.getty.edu``'s AAT record for
"Dutch" (fetched 2026-12-04). ``RecordedPolicy`` answers from a dict of URL → response instead
of the network; the egress checks themselves are tested in ``tests/net``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from lae.net.egress import EgressPolicy, Fetched
from lae.sidecar.build import BuiltEntity, build_entity
from lae.sidecar.datasets import version_graph
from lae.sidecar.sources.getty import (
    ACTIVITY_STREAM,
    DATA_URL,
    LEGACY_URL,
    MAX_BYTES,
    USER_AGENT,
    GettyFetcher,
    canonical_id,
    fetch_to_jsonl,
    getty_policy,
    identifier_of,
    to_linked_art,
)

FIXTURE = Path(__file__).parent / "fixtures" / "getty_aat_300111175.json"
DUTCH = "300111175"


@dataclass(frozen=True)
class RecordedPolicy(EgressPolicy):
    """An egress policy that answers from ``responses`` and records every request."""

    responses: Mapping[str, tuple[int, Any]] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    async def fetch(self, url: str, **kwargs: Any) -> Fetched:  # type: ignore[override]
        headers = {**self.headers, **(kwargs.get("headers") or {})}
        self.requests.append((url, headers))
        status, body = self.responses.get(url, (404, {"error": "not found"}))
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return Fetched(url, status, httpx.Headers({"content-type": "application/json"}), content)


class Clock:
    """A fake monotonic clock that ``sleep`` advances."""

    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds


def recorded() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(FIXTURE.read_text())
    return value


def fetcher(
    tmp_path: Path, responses: Mapping[str, tuple[int, Any]], vocab: str = "aat", **kwargs: Any
) -> tuple[GettyFetcher, RecordedPolicy, Clock]:
    policy = RecordedPolicy(responses=responses)
    clock = Clock()
    made = GettyFetcher(
        vocab, tmp_path / vocab / "raw", policy, sleep=clock.sleep, clock=clock, **kwargs
    )
    return made, policy, clock


def test_ids_are_rewritten_and_language_tags_added() -> None:
    assert canonical_id("https://data.getty.edu/vocab/aat/1") == "http://vocab.getty.edu/aat/1"
    assert canonical_id("http://example.org/x") == "http://example.org/x"
    assert identifier_of("https://data.getty.edu/vocab/ulan/500011051", "ulan") == "500011051"
    assert identifier_of("http://vocab.getty.edu/ulan/500011051", "ulan") == "500011051"
    assert identifier_of("http://vocab.getty.edu/aat/500011051", "ulan") is None
    assert identifier_of("http://vocab.getty.edu/ulan/term/1", "ulan") is None

    record = to_linked_art(recorded())
    assert record["id"] == "http://vocab.getty.edu/aat/300111175"
    language = record["identified_by"][0]["language"][0]
    assert language["notation"] == "en"
    # The fixture is not modified in place.
    assert recorded()["id"].startswith("https://data.getty.edu/")


def test_a_repaired_record_builds_with_an_english_label() -> None:
    built = build_entity(
        to_linked_art(recorded()),
        dataset_id="aat",
        graph=version_graph("aat", "t"),
        context_version=1,
        label_language="en",
    )
    assert isinstance(built, BuiltEntity)
    assert built.uri == "http://vocab.getty.edu/aat/300111175"
    assert json.loads(built.labels)["en"] == "Dutch"
    assert built.default_label == "Dutch"


def test_the_policy_is_the_egress_policy_with_a_generic_user_agent() -> None:
    base = EgressPolicy.from_lists(deny=["internal.example"])
    policy = getty_policy(base)
    assert policy.deny == base.deny and policy.allow == base.allow
    assert policy.max_bytes == MAX_BYTES
    assert policy.headers["User-Agent"] == USER_AGENT == "Laertes-Sidecar/1.0"


async def test_a_record_is_fetched_once_then_read_from_the_cache(tmp_path: Path) -> None:
    url = DATA_URL.format(vocab="aat", identifier=DUTCH)
    made, policy, _ = fetcher(tmp_path, {url: (200, recorded())})
    first = await made.fetch(DUTCH)
    assert first == recorded()
    assert (tmp_path / "aat" / "raw" / f"{DUTCH}.json").is_file()
    assert await made.fetch(DUTCH) == recorded()
    assert [request[0] for request in policy.requests] == [url]
    assert policy.requests[0][1]["Accept"] == "application/ld+json"
    assert policy.requests[0][1]["User-Agent"] == USER_AGENT
    assert made.requests == 1
    assert await made.fetch("../etc/passwd") is None and made.requests == 1


async def test_requests_are_spaced_by_the_interval(tmp_path: Path) -> None:
    made, policy, clock = fetcher(tmp_path, {}, interval=1.0)
    for identifier in ("1", "2", "3"):
        await made.fetch(identifier, follow=False)
    assert len(policy.requests) == 3
    assert clock.slept == [1.0, 1.0]


async def test_a_retired_record_is_replaced_as_lux_does(tmp_path: Path) -> None:
    legacy = LEGACY_URL.format(vocab="aat", identifier="300000001")
    replaced_by = [
        {
            "@id": "http://vocab.getty.edu/aat/300000001",
            "http://purl.org/dc/terms/isReplacedBy": [
                {"@id": "http://vocab.getty.edu/aat/300111175"}
            ],
        }
    ]
    responses = {
        legacy: (200, replaced_by),
        DATA_URL.format(vocab="aat", identifier=DUTCH): (200, recorded()),
    }
    made, policy, _ = fetcher(tmp_path, responses)
    assert await made.fetch("300000001") == recorded()
    assert (tmp_path / "aat" / "raw" / "300000001.replaced").read_text() == DUTCH
    assert len(policy.requests) == 3
    # Next time the mapping and the cache answer.
    assert await made.fetch("300000001") == recorded()
    assert len(policy.requests) == 3
    # A record that is gone without a replacement is None.
    assert await made.fetch("300000002") is None


async def test_fetch_to_jsonl_writes_repaired_records_and_respects_the_limit(
    tmp_path: Path,
) -> None:
    responses = {DATA_URL.format(vocab="aat", identifier=DUTCH): (200, recorded())}
    made, _, _ = fetcher(tmp_path, responses)
    out = tmp_path / "aat.jsonl"
    summary = await fetch_to_jsonl(made, [DUTCH, DUTCH, "", "999", "998"], out, limit=2)
    assert (summary["written"], summary["missing"], summary["skipped_over_limit"]) == (1, 1, 1)
    lines = out.read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["id"] == "http://vocab.getty.edu/aat/300111175"


async def test_changes_are_read_from_the_activity_stream_newest_first(tmp_path: Path) -> None:
    def item(kind: str, uri: str, end: str) -> dict[str, Any]:
        return {"type": kind, "object": {"id": uri, "type": "Type"}, "endTime": end}

    aat = "https://data.getty.edu/vocab/aat/"
    page1, page2 = f"{ACTIVITY_STREAM}/page/1", f"{ACTIVITY_STREAM}/page/2"
    responses = {
        ACTIVITY_STREAM: (200, {"type": "OrderedCollection", "last": {"id": page2}}),
        page2: (
            200,
            {
                "prev": {"id": page1},
                "orderedItems": [
                    item("Update", f"{aat}3", "2026-11-20T00:00:00Z"),
                    item("Create", "https://data.getty.edu/vocab/ulan/500000001", "2026-11-21"),
                    item("Update", f"{aat}1", "2026-11-22T00:00:00Z"),
                    item("Delete", f"{aat}2", "2026-11-23T00:00:00Z"),
                ],
            },
        ),
        page1: (
            200,
            {
                "orderedItems": [
                    item("Update", f"{aat}9", "2026-10-01T00:00:00Z"),
                    item("Update", f"{aat}4", "2026-11-19T00:00:00Z"),
                    item("Update", f"{aat}1", "2026-11-18T00:00:00Z"),
                ],
            },
        ),
    }
    made, policy, _ = fetcher(tmp_path, responses)
    changes = await made.changed_since(datetime(2026, 11, 1, tzinfo=UTC))
    assert [(c.identifier, c.kind) for c in changes] == [
        ("2", "delete"),
        ("1", "update"),
        ("3", "update"),
        ("4", "update"),
    ]
    assert [request[0] for request in policy.requests] == [ACTIVITY_STREAM, page2, page1]


def test_only_getty_vocabularies_are_fetched(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        GettyFetcher("wikidata", tmp_path, EgressPolicy())
