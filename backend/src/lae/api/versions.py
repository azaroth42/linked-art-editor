"""Which stored version of a record a public request asks for (Phase 2 Step 2.16; ADR-0055).

``/id/{uuid}`` serves the current version, the version named by ``?version=N`` (Step 1.6), or the
version a Memento ``Accept-Datetime`` selects (RFC 7089). ``resolve_version`` is the one place
that decides; ``lae.api.public`` serves what it returns and ``timemap`` lists what it can return.

**Mementos.** Every published version is a Memento: each ``record_revisions`` row, and the
current version of a record that has no row for it (a bulk-loaded record, ADR-0023), whose time
is ``records.updated_at``. A Memento's time is when the version was published
(``RecordVersion.modified``), the value of ``Memento-Datetime`` and of ``Last-Modified``. Its URI
(URI-M) is ``<record URI>?version=N``.

**Selection** (RFC 7089 §4.5.3). ``Accept-Datetime`` selects the version with the greatest
publication time at or before the datetime (ties: the higher version). HTTP dates have whole
seconds and ``Memento-Datetime`` is truncated to them, so the comparison is at the second: a
datetime selects every version published within that second or earlier, and asking for the
``Memento-Datetime`` a response gave returns that response's version. A datetime before the
first Memento selects the first Memento, as §4.5.3 requires ("the first or most recent Memento
MUST be selected"), not a 404. A value that is not an RFC 1123 date in GMT (§2.1.1) is 400
``LAE-REC-011`` (§4.5.3: "MUST ... 400 (Bad Request)").

Only the ``(record_id, version)`` index is read to select: the record's revisions, never the
table (``tests/api/test_activity_indexes.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from enum import StrEnum
from typing import Final

from fastapi import status
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.api.records import (
    INVALID_ACCEPT_DATETIME,
    VERSION_NOT_FOUND,
    RecordVersion,
    current_version,
    load_version,
)
from lae.db.models import Record, RecordRevision

ONE_SECOND: Final = timedelta(seconds=1)

_MONTHS: Final = tuple("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())
_DAYS: Final = tuple("Mon Tue Wed Thu Fri Sat Sun".split())
_RFC1123: Final = re.compile(
    r"(?P<day>[A-Z][a-z]{2}), (?P<d>\d{2}) (?P<mon>[A-Z][a-z]{2}) (?P<y>\d{4}) "
    r"(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2}) GMT"
)


class Selection(StrEnum):
    """How the served version was chosen."""

    CURRENT = "current"
    VERSION = "version"
    DATETIME = "datetime"


@dataclass(frozen=True)
class Memento:
    """One published version and when it was published."""

    version: int
    datetime: datetime


@dataclass(frozen=True)
class Resolved:
    """The version a request is served, and how it was chosen."""

    found: RecordVersion
    selection: Selection


def http_date(value: datetime) -> str:
    """Format ``value`` as an RFC 1123 date in GMT (whole seconds)."""
    return format_datetime(value.astimezone(UTC).replace(microsecond=0), usegmt=True)


def parse_accept_datetime(value: str) -> datetime:
    """Parse an ``Accept-Datetime`` value (RFC 1123, GMT); raise 400 ``LAE-REC-011`` if not one."""
    match = _RFC1123.fullmatch(value.strip())
    invalid = ApiError(status.HTTP_400_BAD_REQUEST, INVALID_ACCEPT_DATETIME, {"value": value})
    if match is None or match["mon"] not in _MONTHS or match["day"] not in _DAYS:
        raise invalid
    try:
        parsed = datetime(
            int(match["y"]),
            _MONTHS.index(match["mon"]) + 1,
            int(match["d"]),
            int(match["h"]),
            int(match["m"]),
            int(match["s"]),
            tzinfo=UTC,
        )
    except ValueError:
        raise invalid from None
    if _DAYS[parsed.weekday()] != match["day"]:
        raise invalid
    return parsed


def revision_times(record: Record) -> Select[int, datetime]:
    """Every revision row of ``record`` up to its version (version, time)."""
    return select(RecordRevision.version, RecordRevision.created_at).where(
        RecordRevision.record_id == record.id, RecordRevision.version <= record.version
    )


async def mementos(session: AsyncSession, record: Record) -> list[Memento]:
    """Every published version of ``record``, oldest first (by time, then version)."""
    rows = (await session.execute(revision_times(record))).all()
    found = [Memento(version, created_at) for version, created_at in rows]
    if record.version >= 1 and all(m.version != record.version for m in found):
        found.append(Memento(record.version, record.updated_at))
    return sorted(found, key=lambda m: (m.datetime, m.version))


def at_or_before(record: Record, limit: datetime) -> Select[int, datetime]:
    """The newest revision row of ``record`` published before ``limit`` (version, time)."""
    return (
        select(RecordRevision.version, RecordRevision.created_at)
        .where(
            RecordRevision.record_id == record.id,
            RecordRevision.version <= record.version,
            RecordRevision.created_at < limit,
        )
        .order_by(RecordRevision.created_at.desc(), RecordRevision.version.desc())
        .limit(1)
    )


async def version_at(session: AsyncSession, record: Record, when: datetime) -> int | None:
    """The version ``Accept-Datetime: when`` selects (see the module docstring), else ``None``.

    ``None`` only for a record with no published version.
    """
    limit = when.replace(microsecond=0) + ONE_SECOND
    rows = (await session.execute(at_or_before(record, limit))).all()
    candidates = [Memento(version, created_at) for version, created_at in rows]
    if record.version >= 1 and record.updated_at < limit:
        has_row = await session.scalar(
            select(RecordRevision.id).where(
                RecordRevision.record_id == record.id, RecordRevision.version == record.version
            )
        )
        if has_row is None:
            candidates.append(Memento(record.version, record.updated_at))
    if candidates:
        return max(candidates, key=lambda m: (m.datetime, m.version)).version
    every = await mementos(session, record)
    return every[0].version if every else None


async def resolve_version(
    session: AsyncSession,
    record: Record,
    *,
    version: int | None = None,
    accept_datetime: str | None = None,
) -> Resolved:
    """The version of a published ``record`` that a public request asks for.

    ``?version=N`` wins over ``Accept-Datetime`` (a URI-M is not a TimeGate). Raises 404
    ``LAE-REC-004`` for a version that does not exist and 400 ``LAE-REC-011`` for a malformed
    ``Accept-Datetime``. The caller has checked the record's status.
    """
    if version is not None:
        found = await load_version(session, record, version)
        if found is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, VERSION_NOT_FOUND, {"version": version})
        return Resolved(found, Selection.VERSION)
    if accept_datetime is None:
        return Resolved(current_version(record), Selection.CURRENT)
    when = parse_accept_datetime(accept_datetime)
    selected = await version_at(session, record, when)
    found = None if selected is None else await load_version(session, record, selected)
    if found is None:  # a revision row vanished under us: revisions are append-only, so never
        raise ApiError(status.HTTP_404_NOT_FOUND, VERSION_NOT_FOUND, {"version": selected})
    return Resolved(found, Selection.DATETIME)
