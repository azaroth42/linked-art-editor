"""``lae relabel --check``: are the stored labels what this code would write (contract 1.19c §5.1)?

It writes nothing and takes no lock. For every row of ``entity_labels``, or ``sample`` drawn at
random, it computes the two columns as ``lae.labels.relabel`` does, records and concepts read now,
and compares. ``complete`` is false (exit code 1) when a row differs, when a sidecar dataset could
not be checked because its file cannot be read or is another one, or when nothing was checked.

A difference means that the row was written by another rule, under another label language, by other
concepts, or by hand; ``lae relabel`` puts it right. **It is about ``entity_labels`` only.** The
root ``_label`` of a published record belongs to the document and is never compared: it may be older
than the row in good order, until the record is next published (``docs/questions.md``, "Issue
#368"). A row that a publish, an import or a load wrote before a language concept here was
published or changed is reported: that is what a relabel corrects.

A record and its row are read in one snapshot, and rows that differ are compared again by the
concepts as they are then, so publishes meanwhile are not taken for differences.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import AsyncIterator, Collection, Sequence
from typing import Any, Final

import asyncpg

from lae.autocomplete.build import SourceUnreadable
from lae.bootstrap.common import asyncpg_dsn
from lae.labels.relabel import (
    LOGGER_NAME,
    PROGRESS_SECONDS,
    RELABEL_BATCH,
    Label,
    LiveDataset,
    _look,
    all_pages,
    file_batches,
    live_datasets,
    rule_label,
    stored_label,
)
from lae.labels.state import read_labels_state, wanted_state
from lae.logging import get_logger
from lae.vocab.equivalents import Equivalents, concept_key
from lae.vocab.recognised import LANGUAGES, RecognisedConcepts, load_recognised

MAX_SHOWN: Final = 20
"""Differences, and concepts with two languages, that the summary shows."""

_SAMPLE: Final = "SELECT uri, source FROM entity_labels ORDER BY random() LIMIT $1"
"""Reads the whole table, as the audit of autocomplete does (``lae.autocomplete.audit``)."""
_COUNT_SOURCE: Final = "SELECT count(*) FROM entity_labels WHERE source = $1"
_LANGUAGE_KEYS: Final = frozenset(map(concept_key, LANGUAGES))


def two_languages(known: Equivalents) -> dict[str, list[str]]:
    """The concepts here that name more than one language: names use the first by the order of
    ``lae.vocab.equivalents``, which may not be the one that was meant."""
    found = {}
    for uri, named in sorted(known.items()):
        languages = {concept_key(address) for address in named} & _LANGUAGE_KEYS
        if len(languages) > 1:
            found[uri] = sorted(f"http:{key}" for key in languages)
    return found


class _Check:
    """One check: the concepts, and what was found."""

    def __init__(
        self, conn: asyncpg.Connection, label_language: str, recognised: RecognisedConcepts
    ) -> None:
        self.conn = conn
        self.label_language = label_language
        self.recognised = recognised
        self.checked: Counter[str] = Counter()
        self.different: Counter[str] = Counter()
        self.columns: Counter[str] = Counter()
        self.left_alone = 0
        self.shown: list[dict[str, Any]] = []
        self.sidecars: dict[str, dict[str, Any]] = {}
        self.reported = self.started = time.monotonic()

    def _count(self, source: str, uri: str, stored: Label, expected: Label | None) -> None:
        self.checked[source] += 1
        if expected is None:
            self.left_alone += 1
            return
        if stored == expected:
            return
        self.different[source] += 1
        self.columns["labels"] += stored.labels != expected.labels
        self.columns["default_label"] += stored.default_label != expected.default_label
        if len(self.shown) < MAX_SHOWN:
            self.shown.append(
                {
                    "uri": uri,
                    "source": source,
                    "stored": stored._asdict(),
                    "expected": expected._asdict(),
                }
            )

    def _by_rule(self, rows: Sequence[Any]) -> list[tuple[Any, Label, Label | None]]:
        known, language = self.recognised.known, self.label_language
        return [
            (row, stored, rule_label(row["source"], stored, row["data"], language, known))
            for row in rows
            for stored in (stored_label(row),)
        ]

    async def rows(self, uris: Sequence[str]) -> None:
        """Compare the rows of ``uris``, which no dataset's file describes."""
        rows = await _look(self.conn, uris)
        compared = await asyncio.to_thread(self._by_rule, rows)
        if any(new is not None and new != old for _, old, new in compared):
            now = await load_recognised(self.conn)
            if now.label_digest != self.recognised.label_digest:
                self.recognised = now
                compared = await asyncio.to_thread(self._by_rule, rows)
        for row, old, new in compared:
            self._count(row["source"], row["uri"], old, new)
        self.progress()

    async def dataset(self, dataset: LiveDataset, drawn: Collection[str] | None) -> None:
        """Compare the entities of a dataset, or those ``drawn``, with its file."""
        checked = 0
        outcome: dict[str, Any] = {"source": dataset.source}
        left = None if drawn is None else set(drawn)
        try:
            async for wanted in file_batches(dataset, self.label_language, left):
                for row in await _look(self.conn, list(wanted)) if wanted else []:
                    if row["source"] == dataset.id:
                        checked += 1
                        self._count(dataset.id, row["uri"], stored_label(row), wanted[row["uri"]])
                self.progress()
        except SourceUnreadable as problem:
            outcome["error"] = str(problem)[:500]
        if drawn is not None:
            missing = len(drawn) - checked
        else:
            missing = max(await self.conn.fetchval(_COUNT_SOURCE, dataset.id) - checked, 0)
        now = {live.id: live.graph_iri for live in await live_datasets(self.conn)}
        if now.get(dataset.id) != dataset.graph_iri:
            outcome["error"] = "the dataset was loaded or unloaded during the check; run it again"
        elif "error" not in outcome and missing > dataset.stale:
            outcome["error"] = (
                f"{missing} entities are not in the file, and its load left {dataset.stale}: "
                "it is not the file the dataset was loaded from"
            )
        self.sidecars[dataset.id] = {**outcome, "checked": checked, "not_checked": missing}

    def progress(self) -> None:
        now = time.monotonic()
        if now - self.reported >= PROGRESS_SECONDS:
            self.reported = now
            get_logger(LOGGER_NAME).info(
                "relabel_check_progress",
                checked=self.checked.total(),
                differences=self.different.total(),
                seconds=round(now - self.started),
            )


async def _drawn(conn: asyncpg.Connection, sample: int) -> dict[str, list[str]]:
    drawn: dict[str, list[str]] = {}
    for row in await conn.fetch(_SAMPLE, sample):
        drawn.setdefault(row["source"], []).append(row["uri"])
    return drawn


async def _sample_pages(uris: Sequence[str], batch: int) -> AsyncIterator[Sequence[str]]:
    for start in range(0, len(uris), batch):
        yield uris[start : start + batch]


async def check(
    database_url: str,
    label_language: str,
    *,
    sample: int | None = None,
    batch: int = RELABEL_BATCH,
) -> dict[str, Any]:
    """Compare all rows, or ``sample`` of them, with the rule; return the summary."""
    started = time.perf_counter()
    conn = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        recognised = await load_recognised(conn)
        state = await read_labels_state(conn)
        run = _Check(conn, label_language, recognised)
        live = await live_datasets(conn)
        if sample is None:
            pages: AsyncIterator[Sequence[str]] = all_pages(conn, batch)
            drawn: dict[str, list[str]] = {}
        else:
            drawn = await _drawn(conn, sample)
            files = {dataset.id for dataset in live}
            others = [uri for source, uris in drawn.items() if source not in files for uri in uris]
            pages = _sample_pages(sorted(others), batch)
        async for uris in pages:
            await run.rows(uris)
        for dataset in live:
            if sample is None or dataset.id in drawn:
                await run.dataset(dataset, None if sample is None else drawn[dataset.id])
        empty = not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM entity_labels)")
    finally:
        await conn.close()
    two = two_languages(run.recognised.known)
    wanted = wanted_state(run.recognised.label_digest, label_language)
    failed = any("error" in dataset for dataset in run.sidecars.values())
    return {
        "command": "relabel --check",
        "label_language": label_language,
        "sample": sample,
        "checked": run.checked.total(),
        "checked_by_source": dict(sorted(run.checked.items())),
        "differences": run.different.total(),
        "differences_by_source": dict(sorted(run.different.items())),
        "differences_by_column": dict(sorted(run.columns.items())),
        "first_differences": run.shown,
        "left_alone": run.left_alone,
        "sidecars": run.sidecars,
        "concepts_with_two_languages": len(two),
        "first_concepts_with_two_languages": dict(list(two.items())[:MAX_SHOWN]),
        "state": None if state is None else state._asdict(),
        "stale": state != wanted and not empty,
        "complete": not run.different and not failed and (bool(run.checked) or empty),
        "seconds": round(time.perf_counter() - started, 2),
    }
