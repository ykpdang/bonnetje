"""Async engine and transactional session helpers."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import lru_cache
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from bonnetje.config import get_settings


def make_engine(url: str) -> AsyncEngine:
    """Create an async engine for a database URL.

    SQL errors and logs never show the bound parameters, which can hold receipts, emails
    or encrypted tokens.

    :param url: SQLAlchemy URL using the asyncpg driver.
    :return: The new engine.
    """
    return create_async_engine(url, pool_pre_ping=True, hide_parameters=True)


@lru_cache
def _sessionmaker() -> async_sessionmaker[AsyncSession]:
    engine = make_engine(get_settings().database_url)
    return async_sessionmaker(engine, expire_on_commit=False)


def process_engine() -> AsyncEngine:
    """Return the engine the process sessions use.

    :return: The engine for the configured database URL.
    """
    return _sessionmaker().kw["bind"]


async def dispose_engine() -> None:
    """Close the process engine's pooled connections; the next session opens a new engine.

    Call it before the event loop ends, so no connection is left to close without a loop.
    """
    await process_engine().dispose()
    _sessionmaker.cache_clear()


@asynccontextmanager
async def system_session() -> AsyncGenerator[AsyncSession]:
    """Open a transaction without a user. Commits on exit, rolls back on error.

    :return: The session bound to the transaction.
    """
    async with _sessionmaker()() as session, session.begin():
        yield session


@asynccontextmanager
async def user_session(user_id: UUID) -> AsyncGenerator[AsyncSession]:
    """Open a transaction scoped to one user.

    The user id is set as the transaction-local setting app.user_id.
    Commits on exit, rolls back on error.

    :param user_id: The user the transaction acts for.
    :return: The session bound to the transaction.
    """
    async with _sessionmaker()() as session, session.begin():
        await session.execute(
            text("select set_config('app.user_id', :id, true)"), {"id": str(user_id)}
        )
        yield session
