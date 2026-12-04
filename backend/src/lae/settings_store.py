"""``system_settings``: the settings an administrator changes at run time (Phase 2 Step 2.17).

``lae.settings`` holds what a process reads from its environment when it starts; this module
holds what the System Admin edits on the Settings page while everything runs (spec §10.5). Each
setting has a key, a type, a default and typed accessor on :class:`SettingsStore`:

======================== =============================== =========================================
key                      type                            default
======================== =============================== =========================================
draft_ttl_days           int, 1–365                      ``LAE_DRAFT_TTL_DAYS`` (5)
qlever_rebuild_threshold int, at least 1000              1 000 000 delta triples
sparql_public_timeout_s  int, 1–300 seconds              30
sparql_public_rate_limit int, 1–100 000 per minute       60 requests per client address
egress_allow             list of host names / networks   ``LAE_EGRESS_ALLOW`` (ADR-0054)
egress_deny              list of host names / networks   ``LAE_EGRESS_DENY``
maintenance_mode         bool                            false
maintenance_banner       LangMap (BCP 47 tag → text)     ``{}``
======================== =============================== =========================================

A key has a row only once it was written; until then its value is the default, which for
``draft_ttl_days`` and the two egress lists is the process's environment setting (the values
an installation had before Step 2.17 keep applying until an administrator saves another).
Values are validated when written and again when read; a stored value that no longer validates
(edited by hand) is logged and replaced by the default, with the row's version, so that the
Settings page can write a good value over it.

**Writing.** Only :meth:`SettingsStore.set` writes: in one transaction it locks the row, checks
the caller's ``expected_version`` (optimistic concurrency: 409 when another write came first),
writes the value with ``version + 1`` (1 for the first write) and one ``admin_audit_log`` row
(``settings.update``, ``before``/``after`` = ``{value, version}``), so every earlier value is
in the audit log.

**Reading and caching across processes.** ``api``, ``crdt-ws`` and ``scheduler`` each hold one
store. Reads are served from a snapshot of the whole table that is at most ``CACHE_SECONDS``
(1 s) old: one ``SELECT`` per second per process at most, and only when a setting is read. A
write is visible at once in the process that made it (the store drops its snapshot), in
``crdt-ws`` as soon as ``api``'s broadcast arrives (``POST /internal/system/broadcast`` drops
it there; a read that was under way when the snapshot was dropped answers its caller but is
not kept, since it may be from before the write), and everywhere else within ``CACHE_SECONDS``.
Readers that must see the committed
value now pass ``fresh=True`` (the publish gate of maintenance mode does, with the request's
session). If the database cannot be read, the last snapshot is used (and logged); without one,
the error is raised.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Final
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, TypeAdapter, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.db.models import SystemSetting
from lae.labels.langtags import normalize_tag
from lae.logging import get_logger
from lae.settings import Settings

CACHE_SECONDS: Final = 1.0
"""Longest time a process serves a setting from its snapshot after another process wrote it."""

AUDIT_ACTION: Final = "settings.update"

MAX_BANNER_LANGUAGES: Final = 50
MAX_BANNER_LENGTH: Final = 1000
MAX_EGRESS_ENTRIES: Final = 500

logger = get_logger(__name__)


class SettingError(Exception):
    """A write was refused: ``code`` (``LAE-OPS-NNN``) and ``params``."""

    def __init__(self, code: str, params: Mapping[str, Any]) -> None:
        super().__init__(code)
        self.code = code
        self.params = dict(params)


UNKNOWN_SETTING: Final = "LAE-OPS-002"
"""404: no setting has this key; param ``key``."""
INVALID_VALUE: Final = "LAE-OPS-003"
"""422: the value does not fit the setting; params ``key``, ``reason``."""
VERSION_CONFLICT: Final = "LAE-OPS-004"
"""409: the setting was written since the caller read it; params ``key``, ``version``."""


def _check_egress(entries: list[str]) -> list[str]:
    from lae.net.egress import parse_rules

    cleaned = [entry.strip() for entry in entries if entry.strip()]
    parse_rules(cleaned)  # ValueError names the bad entry
    return cleaned


def _check_banner(value: dict[str, str]) -> dict[str, str]:
    banner: dict[str, str] = {}
    for raw_tag, text in value.items():
        tag = normalize_tag(raw_tag)
        if tag is None:
            raise ValueError(f"{raw_tag!r} is not a language tag")
        if not text.strip():
            raise ValueError(f"the text for {tag} is empty")
        banner[tag] = text.strip()
    return banner


DraftTtlDays = Annotated[StrictInt, Field(ge=1, le=365)]
RebuildThreshold = Annotated[StrictInt, Field(ge=1000)]
TimeoutSeconds = Annotated[StrictInt, Field(ge=1, le=300)]
RatePerMinute = Annotated[StrictInt, Field(ge=1, le=100_000)]
EgressList = Annotated[
    list[Annotated[str, Field(max_length=253)]], Field(max_length=MAX_EGRESS_ENTRIES)
]
Banner = Annotated[
    dict[
        Annotated[str, Field(min_length=1, max_length=35)],
        Annotated[str, Field(max_length=MAX_BANNER_LENGTH)],
    ],
    Field(max_length=MAX_BANNER_LANGUAGES),
]


@dataclass(frozen=True)
class SettingSpec:
    """One setting: its validator and its default (which may come from the environment)."""

    key: str
    adapter: TypeAdapter[Any]
    default: Callable[[Settings], Any]
    check: Callable[[Any], Any] | None = None
    """Further validation and normalization after the type check (raises ``ValueError``)."""

    def validate(self, value: Any) -> Any:
        """Return the normalized value, or raise ``ValueError`` with the reason."""
        try:
            checked = self.adapter.validate_python(value)
        except ValidationError as exc:
            first = exc.errors()[0]
            raise ValueError(first.get("msg", "invalid value")) from exc
        return self.check(checked) if self.check is not None else checked


SPECS: Final[dict[str, SettingSpec]] = {
    spec.key: spec
    for spec in (
        SettingSpec("draft_ttl_days", TypeAdapter(DraftTtlDays), lambda s: s.draft_ttl_days),
        SettingSpec("qlever_rebuild_threshold", TypeAdapter(RebuildThreshold), lambda s: 1_000_000),
        SettingSpec("sparql_public_timeout_s", TypeAdapter(TimeoutSeconds), lambda s: 30),
        SettingSpec("sparql_public_rate_limit", TypeAdapter(RatePerMinute), lambda s: 60),
        SettingSpec(
            "egress_allow",
            TypeAdapter(EgressList),
            lambda s: list(s.egress_allow),
            _check_egress,
        ),
        SettingSpec(
            "egress_deny",
            TypeAdapter(EgressList),
            lambda s: list(s.egress_deny),
            _check_egress,
        ),
        SettingSpec("maintenance_mode", TypeAdapter(StrictBool), lambda s: False),
        SettingSpec("maintenance_banner", TypeAdapter(Banner), lambda s: {}, _check_banner),
    )
}
"""Every setting, in the order the Settings page lists them."""


@dataclass(frozen=True)
class SettingValue:
    """A setting as read: its value, and ``version`` 0 while it has its default."""

    key: str
    value: Any
    version: int
    default: Any
    updated_by: UUID | None = None
    updated_at: datetime | None = None

    @property
    def is_default(self) -> bool:
        """True while nobody has written the setting."""
        return self.version == 0


class SettingsStore:
    """The ``system_settings`` of one process: typed accessors, a short cache, and ``set``."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        cache_seconds: float = CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self.cache_seconds = cache_seconds
        self._clock = clock
        self._snapshot: dict[str, SettingValue] | None = None
        self._loaded_at = 0.0
        self._dropped = 0
        """How often ``invalidate`` ran: a read that began before the last one is not kept."""
        self._lock = asyncio.Lock()

    # -- reading -------------------------------------------------------------------------------

    def invalidate(self) -> None:
        """Drop the snapshot: the next read goes to the database."""
        self._snapshot = None
        self._dropped += 1

    def _row_value(self, row: SystemSetting) -> SettingValue | None:
        spec = SPECS.get(row.key)
        if spec is None:
            return None  # a key of a later release, or a typo made by hand
        default = spec.default(self._settings)
        try:
            value = spec.validate(row.value)
        except ValueError as exc:
            logger.warning("setting_invalid_in_database", key=row.key, error=str(exc))
            # The row's version, not 0: ``set`` checks the caller's version against the row.
            return SettingValue(row.key, default, row.version, default)
        return SettingValue(row.key, value, row.version, default, row.updated_by, row.updated_at)

    def _defaults(self) -> dict[str, SettingValue]:
        values = {}
        for key, spec in SPECS.items():
            default = spec.default(self._settings)
            values[key] = SettingValue(key, default, 0, default)
        return values

    async def read(self, session: AsyncSession) -> dict[str, SettingValue]:
        """Every setting as committed now, read through ``session`` (no cache)."""
        values = self._defaults()
        for row in (await session.scalars(select(SystemSetting))).all():
            read = self._row_value(row)
            if read is not None:
                values[read.key] = read
        return values

    async def values(self, *, fresh: bool = False) -> dict[str, SettingValue]:
        """Every setting, from the snapshot unless it is older than ``cache_seconds``."""
        snapshot = self._snapshot
        if not fresh and snapshot is not None:
            if self._clock() - self._loaded_at < self.cache_seconds:
                return snapshot
        async with self._lock:
            snapshot = self._snapshot
            if not fresh and snapshot is not None:
                if self._clock() - self._loaded_at < self.cache_seconds:
                    return snapshot  # another task refreshed it while this one waited
            started, dropped = self._clock(), self._dropped
            try:
                async with self._sessions() as session:
                    loaded = await self.read(session)
            except Exception:
                if snapshot is None or fresh:
                    raise
                logger.warning("settings_unreadable_using_snapshot", exc_info=True)
                return snapshot
            if dropped == self._dropped:  # else a write may have committed after this read
                self._snapshot, self._loaded_at = loaded, started
            return loaded

    async def get(self, key: str, *, fresh: bool = False) -> Any:
        """The value of one setting."""
        return (await self.values(fresh=fresh))[key].value

    async def draft_ttl_days(self, *, fresh: bool = False) -> int:
        """Days without activity after which the reaper discards a draft (decision B7)."""
        return int(await self.get("draft_ttl_days", fresh=fresh))

    async def qlever_rebuild_threshold(self, *, fresh: bool = False) -> int:
        """Delta triples above which a blue/green rebuild is due (Step 2.18)."""
        return int(await self.get("qlever_rebuild_threshold", fresh=fresh))

    async def sparql_public_timeout_s(self, *, fresh: bool = False) -> int:
        """Seconds a query of the public ``/sparql`` proxy may take."""
        return int(await self.get("sparql_public_timeout_s", fresh=fresh))

    async def sparql_public_rate_limit(self, *, fresh: bool = False) -> int:
        """Requests per minute one client address may send to the public ``/sparql`` proxy."""
        return int(await self.get("sparql_public_rate_limit", fresh=fresh))

    async def egress_allow(self, *, fresh: bool = False) -> list[str]:
        """Hosts and networks user-supplied URLs may be fetched from (ADR-0054)."""
        return list(await self.get("egress_allow", fresh=fresh))

    async def egress_deny(self, *, fresh: bool = False) -> list[str]:
        """Hosts and networks user-supplied URLs are never fetched from (ADR-0054)."""
        return list(await self.get("egress_deny", fresh=fresh))

    async def maintenance_mode(self, *, fresh: bool = False) -> bool:
        """Read-only maintenance mode: publishing and draft writes are refused."""
        return bool(await self.get("maintenance_mode", fresh=fresh))

    async def maintenance_banner(self, *, fresh: bool = False) -> dict[str, str]:
        """The notice every editor sees (language tag → text; empty: none)."""
        return dict(await self.get("maintenance_banner", fresh=fresh))

    # -- writing -------------------------------------------------------------------------------

    async def set(
        self,
        key: str,
        value: Any,
        actor: UUID | None,
        *,
        expected_version: int | None = None,
    ) -> SettingValue:
        """Write one setting with ``version + 1`` and an audit row, in one transaction.

        ``expected_version`` is the version the caller read (0 for a setting at its default);
        ``None`` skips the check. Raises :class:`SettingError` (``LAE-OPS-002`` unknown key,
        ``-003`` invalid value, ``-004`` another write came first).
        """
        spec = SPECS.get(key)
        if spec is None:
            raise SettingError(UNKNOWN_SETTING, {"key": key})
        try:
            checked = spec.validate(value)
        except ValueError as exc:
            raise SettingError(INVALID_VALUE, {"key": key, "reason": str(exc)}) from exc
        default = spec.default(self._settings)
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(SystemSetting).where(SystemSetting.key == key).with_for_update()
            )
            current = 0 if row is None else row.version
            if expected_version is not None and expected_version != current:
                raise SettingError(VERSION_CONFLICT, {"key": key, "version": current})
            before = (
                {"value": default, "version": 0}
                if row is None
                else {"value": row.value, "version": row.version}
            )
            if row is None:
                inserted = await session.scalar(
                    insert(SystemSetting)
                    .values(key=key, value=checked, version=1, updated_by=actor)
                    .on_conflict_do_nothing(index_elements=[SystemSetting.key])
                    .returning(SystemSetting.version)
                )
                if inserted is None:  # written by another transaction since our SELECT
                    raise SettingError(VERSION_CONFLICT, {"key": key, "version": None})
                version = 1
            else:
                version = row.version + 1
                await session.execute(
                    update(SystemSetting)
                    .where(SystemSetting.key == key)
                    .values(value=checked, version=version, updated_by=actor, updated_at=func.now())
                )
            await write_admin_audit(
                session,
                actor_id=actor,
                action=AUDIT_ACTION,
                target=key,
                before=before,
                after={"value": checked, "version": version},
            )
            updated_at = await session.scalar(
                select(SystemSetting.updated_at).where(SystemSetting.key == key)
            )
        self.invalidate()
        logger.info("setting_written", key=key, version=version)
        return SettingValue(key, checked, version, default, actor, updated_at)
