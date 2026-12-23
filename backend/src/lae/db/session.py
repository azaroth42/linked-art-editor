"""The async SQLAlchemy engine and the per-request session dependency.

``create_app`` (``lae.app``) opens one engine per process in its lifespan and stores it, with its
session factory, on ``app.state``; endpoints receive a session through ``Depends(get_session)``.

The pool's size comes from the settings (``LAE_DB_POOL_SIZE``, ``LAE_DB_MAX_OVERFLOW``,
``LAE_DB_POOL_TIMEOUT``; ADR-0071). A session holds one pooled connection from its first statement
to the end of its transaction, so an endpoint that waits for QLever calls ``release_connection``
first. A request that finds no free connection in time is answered 503 ``LAE-OPS-015``
(``lae.ops.errors.pool_exhausted_handler``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

from lae.settings import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Create the process-wide async engine; connections are checked before each checkout."""
    return _create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return the session factory bound to ``engine`` (objects stay usable after commit)."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: an ``AsyncSession`` for this request, closed when it ends."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session


async def release_connection(session: AsyncSession) -> None:
    """Give the session's connection back to the pool; its next statement takes one again.

    For read-only requests about to wait for another service. It rolls back, as closing the
    session would, so call it only when nothing written is still uncommitted. ORM objects loaded
    before are expired; rows and dataclasses are not affected.
    """
    await session.rollback()
