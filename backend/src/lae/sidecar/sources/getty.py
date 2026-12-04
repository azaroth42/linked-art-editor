"""Getty AAT, ULAN and TGN from ``data.getty.edu``, one record at a time (Phase 2 Step 2.14).

The Getty vocabularies are published as Linked Art, so a record needs only light repair before
``lae.sidecar.ingest`` reads it (``to_linked_art``):

- the root ``id`` comes as ``https://data.getty.edu/vocab/<vocab>/<n>``, but every reference
  (and the AAT rows already in ``entity_labels``) uses ``http://vocab.getty.edu/<vocab>/<n>``,
  so every ``id`` in that namespace is rewritten (as LUX's fetcher does for the root);
- a Name's ``language`` is ``http://vocab.getty.edu/language/<code>``, which is not an AAT
  concept, so ``lae.labels.langtags`` could not tag it: the code is added as the Language's
  ``notation`` when it is a well-formed BCP 47 tag.

**Fetching** (``GettyFetcher``). ``GET https://data.getty.edu/vocab/<vocab>/<n>`` with
``Accept: application/ld+json``, through the egress policy (``lae.net.egress``, ADR-0054) with a
generic ``User-Agent``, at most one request per ``interval`` seconds (default 1 s), and the raw
JSON cached under ``<sidecar_dir>/<vocab>/raw/<n>.json``: a cached record is never fetched
again. A record that is not there (any status but 200) may have been replaced: as LUX's
``GettyFetcher`` does, the legacy ``http://vocab.getty.edu/<vocab>/<n>.jsonld`` is asked for
``dc:isReplacedBy``, and the replacement is fetched instead (``<n>.replaced`` records the
mapping).

**Changes** (``changed_since``). Getty's ActivityStreams collection is walked from its last page
backwards, newest item first, until an item's ``endTime`` is older than ``since``; items of
other vocabularies are skipped (LUX's ``GettyProtocol``). It returns the identifiers that
changed, newest first, and the deletions; fetch the others with ``GettyFetcher(refresh=True)``.

Vendored logic from ``lux/data-pipeline/lux_pipeline/sources/getty/fetcher.py`` and
``getty/harvester.py`` @ 57bb5f2e (redirect and replacement handling, stream filtering),
rewritten for ``httpx`` and the egress policy.

No bulk harvesting: the CLI caps a run (``MAX_RECORDS``); a full vocabulary comes from a dump
(``docs/questions.md``, "Step 2.14").
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NamedTuple

import orjson

from lae.labels.langtags import normalize_tag
from lae.logging import get_logger
from lae.net.egress import EgressPolicy, Fetched

GETTY_VOCABULARIES: Final = ("aat", "ulan", "tgn")
DATA_URL: Final = "https://data.getty.edu/vocab/{vocab}/{identifier}"
LEGACY_URL: Final = "http://vocab.getty.edu/{vocab}/{identifier}.jsonld"
ACTIVITY_STREAM: Final = "https://data.getty.edu/vocab/activity-stream"
DATA_PREFIX: Final = "https://data.getty.edu/vocab/"
CANONICAL_PREFIX: Final = "http://vocab.getty.edu/"
LANGUAGE_PREFIX: Final = "http://vocab.getty.edu/language/"
REPLACED_BY: Final = "http://purl.org/dc/terms/isReplacedBy"
USER_AGENT: Final = "Laertes-Sidecar/1.0"
"""Generic, with no personal or institutional detail."""
MAX_BYTES: Final = 16 * 1024 * 1024
"""A Getty record or stream page can pass the introspection proxy's 2 MiB."""
TIMEOUT_S: Final = 30.0
MIN_INTERVAL_S: Final = 1.0
MAX_RECORDS: Final = 1000
"""Most records one ``lae sidecar getty`` run fetches from the network."""
MAX_PAGES: Final = 50
"""Most stream pages one ``changed_since`` walks."""

logger = get_logger(__name__)

Sleep = Callable[[float], Awaitable[None]]


class Change(NamedTuple):
    """One entry of the activity stream that concerns the vocabulary."""

    identifier: str
    kind: str
    """``create``, ``update``, ``delete``, ``move``, ``merge``, ``split`` (lower case)."""
    end_time: str


def getty_policy(policy: EgressPolicy) -> EgressPolicy:
    """``policy`` with the Getty adapter's limits and a generic ``User-Agent``."""
    return dataclasses.replace(
        policy,
        max_bytes=MAX_BYTES,
        timeout=TIMEOUT_S,
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"},
    )


def canonical_id(uri: str) -> str:
    """``https://data.getty.edu/vocab/<v>/<n>`` → ``http://vocab.getty.edu/<v>/<n>``."""
    if uri.startswith(DATA_PREFIX):
        return CANONICAL_PREFIX + uri[len(DATA_PREFIX) :]
    return uri


def _repair(value: Any) -> Any:
    if isinstance(value, list):
        return [_repair(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {key: _repair(item) for key, item in value.items()}
    if isinstance(out.get("id"), str):
        out["id"] = canonical_id(out["id"])
        uri = out["id"]
        if (
            out.get("type") == "Language"
            and uri.startswith(LANGUAGE_PREFIX)
            and "notation" not in out
            and (tag := normalize_tag(uri[len(LANGUAGE_PREFIX) :])) is not None
        ):
            out["notation"] = tag
    return out


def to_linked_art(raw: Mapping[str, Any]) -> dict[str, Any]:
    """A fetched Getty record repaired for ingestion (see the module docstring)."""
    repaired: dict[str, Any] = _repair(dict(raw))
    return repaired


def identifier_of(uri: str, vocab: str) -> str | None:
    """The record number in a Getty URI of ``vocab`` (either spelling), else ``None``."""
    for prefix in (f"{DATA_PREFIX}{vocab}/", f"{CANONICAL_PREFIX}{vocab}/"):
        if uri.startswith(prefix):
            rest = uri[len(prefix) :]
            return rest if rest.isdigit() else None
    return None


class GettyFetcher:
    """Fetches and caches one vocabulary's records (module docstring)."""

    def __init__(
        self,
        vocab: str,
        cache_dir: Path,
        policy: EgressPolicy,
        *,
        interval: float = MIN_INTERVAL_S,
        refresh: bool = False,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if vocab not in GETTY_VOCABULARIES:
            raise ValueError(f"not a Getty vocabulary: {vocab!r}")
        self.vocab = vocab
        self.cache_dir = cache_dir
        self.policy = getty_policy(policy)
        self.interval = interval
        self.refresh = refresh
        self.sleep = sleep
        self.clock = clock
        self.requests = 0
        self._last: float | None = None

    async def _get(self, url: str) -> Fetched:
        if self._last is not None:
            wait = self.interval - (self.clock() - self._last)
            if wait > 0:
                await self.sleep(wait)
        self._last = self.clock()
        self.requests += 1
        return await self.policy.fetch(url, headers={"Accept": "application/ld+json"})

    def _cached(self, identifier: str) -> dict[str, Any] | None:
        path = self.cache_dir / f"{identifier}.json"
        if self.refresh or not path.is_file():
            return None
        value = orjson.loads(path.read_bytes())
        return value if isinstance(value, dict) else None

    def _store(self, identifier: str, data: dict[str, Any]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{identifier}.json").write_bytes(orjson.dumps(data))

    async def fetch(self, identifier: str, *, follow: bool = True) -> dict[str, Any] | None:
        """The raw record ``identifier`` (cached, else fetched), its replacement, or ``None``."""
        if not identifier.isdigit():
            logger.warning("getty_bad_identifier", vocab=self.vocab, identifier=identifier)
            return None
        replaced = self.cache_dir / f"{identifier}.replaced"
        if not self.refresh and replaced.is_file() and follow:
            return await self.fetch(replaced.read_text().strip(), follow=False)
        cached = self._cached(identifier)
        if cached is not None:
            return cached
        fetched = await self._get(DATA_URL.format(vocab=self.vocab, identifier=identifier))
        data = _json(fetched) if fetched.status == 200 else None
        if isinstance(data, dict):
            self._store(identifier, data)
            return data
        if not follow:
            return None
        replacement = await self._replacement(identifier)
        if replacement is None:
            logger.info("getty_not_found", vocab=self.vocab, identifier=identifier)
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        replaced.write_text(replacement)
        return await self.fetch(replacement, follow=False)

    async def _replacement(self, identifier: str) -> str | None:
        """``dc:isReplacedBy`` of a retired record, from the legacy JSON-LD (as LUX does)."""
        fetched = await self._get(LEGACY_URL.format(vocab=self.vocab, identifier=identifier))
        data = _json(fetched) if fetched.status == 200 else None
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            return None
        try:
            new_uri = data[0][REPLACED_BY][0]["@id"]
        except (KeyError, IndexError, TypeError):
            return None
        if not isinstance(new_uri, str):
            return None
        return identifier_of(new_uri, self.vocab) or identifier_of(
            new_uri.replace("https://", "http://"), self.vocab
        )

    async def _page(self, url: str) -> dict[str, Any] | None:
        fetched = await self._get(url)
        data = _json(fetched) if fetched.status == 200 else None
        return data if isinstance(data, dict) else None

    async def changed_since(
        self, since: datetime, *, stream: str = ACTIVITY_STREAM, max_pages: int = MAX_PAGES
    ) -> list[Change]:
        """The vocabulary's changes after ``since``, newest first (module docstring)."""
        cutoff = since.isoformat()
        collection = await self._page(stream)
        page_url = _ref(collection.get("last")) if collection else None
        changes: dict[str, Change] = {}
        pages = 0
        while page_url and pages < max_pages:
            page = await self._page(page_url)
            pages += 1
            if page is None:
                break
            items = page.get("orderedItems")
            done = False
            for item in reversed(items if isinstance(items, list) else []):
                end = item.get("endTime") if isinstance(item, dict) else None
                if not isinstance(end, str):
                    continue
                if end < cutoff:
                    done = True
                    break
                obj = item.get("object")
                uri = obj.get("id") if isinstance(obj, dict) else None
                identifier = identifier_of(uri, self.vocab) if isinstance(uri, str) else None
                if identifier is None or identifier in changes:
                    continue
                kind = str(item.get("type", "update")).lower()
                changes[identifier] = Change(identifier, kind, end)
            previous = _ref(page.get("prev"))
            page_url = None if done or previous == page_url else previous
        return list(changes.values())


def _ref(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("id"), str):
        found: str = value["id"]
        return found
    return None


def _json(fetched: Fetched) -> Any:
    try:
        return orjson.loads(fetched.content)
    except orjson.JSONDecodeError:
        return None


async def fetch_to_jsonl(
    fetcher: GettyFetcher, identifiers: Iterable[str], out: Path, *, limit: int = MAX_RECORDS
) -> dict[str, Any]:
    """Fetch (or read from the cache) each identifier and write its repaired record to ``out``.

    At most ``limit`` network requests are made; the identifiers after that are skipped and
    counted. Returns a summary.
    """
    written = missing = skipped = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    with out.open("w", encoding="utf-8") as handle:
        for identifier in identifiers:
            identifier = identifier.strip()
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            if fetcher.requests >= limit and fetcher._cached(identifier) is None:
                skipped += 1
                continue
            raw = await fetcher.fetch(identifier)
            if raw is None:
                missing += 1
                continue
            handle.write(json.dumps(to_linked_art(raw), ensure_ascii=False) + "\n")
            written += 1
    return {
        "vocab": fetcher.vocab,
        "out": str(out),
        "written": written,
        "missing": missing,
        "skipped_over_limit": skipped,
        "requests": fetcher.requests,
    }
