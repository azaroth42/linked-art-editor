"""Helpers of the Step 2.17 tests: write and reset ``system_settings`` of the test database.

The test database is shared by the tests of one pytest worker, which run one after the other;
a test that turns maintenance mode on resets the settings when it ends (``reset_settings``), so
the next test sees the defaults again.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.settings import Settings
from lae.settings_store import SettingsStore, SettingValue


def store_of(engine: AsyncEngine, settings: Settings | None = None) -> SettingsStore:
    """A ``SettingsStore`` on the test engine (no cache, so every read is fresh)."""
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    return SettingsStore(sessions, settings or Settings(), cache_seconds=0.0)


async def set_setting(engine: AsyncEngine, key: str, value: Any) -> SettingValue:
    """Write one setting as an anonymous actor (with its audit row)."""
    return await store_of(engine).set(key, value, None)


async def reset_settings(engine: AsyncEngine) -> None:
    """Remove every ``system_settings`` row: every setting is at its default again."""
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("DELETE FROM system_settings"))
