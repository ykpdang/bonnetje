"""Locks that hold across every process that uses the database.

account_lock is a per-user lock around everything that uses a user's AH tokens. AH rotates
the refresh token on every refresh. Two refreshes for the same account at once would send a
used token, and AH would then refuse the account until the user links it again. Everything
that uses the tokens (the sync, check-ah, refetch and estimate-categories) therefore holds
this lock while it does, and authorized_client refuses to run without it.

named_lock is the same kind of lock under any name, such as the one around the worker's
notification pass or the one around the catalogue crawl's anonymous token.

Each lock is a Postgres session-level advisory lock. It is held on a connection of its own
for as long as the work runs, outside any transaction, and is released when the work ends or
the connection closes.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from uuid import UUID

from sqlalchemy import text

from bonnetje.db.engine import process_engine

log = logging.getLogger("bonnetje.sync.lock")

LOCK_POLL_SECONDS = 1.0
_TRY_LOCK = text("select pg_try_advisory_lock(hashtext(:key))")
_UNLOCK = text("select pg_advisory_unlock(hashtext(:key))")
# The users whose lock the current task holds, inherited by tasks it starts.
_held: ContextVar[frozenset[UUID]] = ContextVar("held_account_locks", default=frozenset())


class LockBusy(Exception):
    """Someone else holds the lock."""


class AccountBusy(LockBusy):
    """Another sync or check-ah is using the user's AH account."""


def _key(user_id: UUID) -> str:
    return f"bonnetje-sync:{user_id}"


def is_held(user_id: UUID) -> bool:
    """Tell whether the current task holds the user's account lock.

    :param user_id: The account's user.
    :return: True inside an account_lock block for that user.
    """
    return user_id in _held.get()


@asynccontextmanager
async def account_lock(user_id: UUID, *, wait_seconds: float = 0.0) -> AsyncGenerator[None]:
    """Hold the user's AH account lock for the duration of the block.

    :param user_id: The account's user.
    :param wait_seconds: How long to keep trying while someone else holds the lock; 0 tries
        once.
    :raises AccountBusy: If the lock is still held by someone else after wait_seconds.
    """

    def busy() -> LockBusy:
        return AccountBusy("another sync or check-ah is using this AH account")

    async with _advisory_lock(_key(user_id), wait_seconds, busy):
        held = _held.set(_held.get() | {user_id})
        try:
            yield
        finally:
            _held.reset(held)


@asynccontextmanager
async def named_lock(name: str, *, wait_seconds: float = 0.0) -> AsyncGenerator[None]:
    """Hold the lock of a name for the duration of the block.

    :param name: The lock's name.
    :param wait_seconds: How long to keep trying while someone else holds the lock; 0 tries
        once.
    :raises LockBusy: If the lock is still held by someone else after wait_seconds.
    """

    def busy() -> LockBusy:
        return LockBusy(f"the lock {name} is held elsewhere")

    async with _advisory_lock(name, wait_seconds, busy):
        yield


@asynccontextmanager
async def _advisory_lock(
    name: str, wait_seconds: float, busy: Callable[[], LockBusy]
) -> AsyncGenerator[None]:
    """Hold the advisory lock of a name, raising busy() when it stays taken."""
    key = {"key": name}
    deadline = time.monotonic() + wait_seconds
    async with process_engine().connect() as conn:
        while not (await conn.execute(_TRY_LOCK, key)).scalar_one():
            await conn.rollback()
            if time.monotonic() >= deadline:
                raise busy()
            await asyncio.sleep(LOCK_POLL_SECONDS)
        # End the transaction the query opened; the session-level lock outlives it.
        await conn.commit()
        try:
            yield
        finally:
            try:
                await conn.execute(_UNLOCK, key)
                await conn.commit()
            except BaseException as error:
                # Closing the connection releases the lock, so it never returns to the pool
                # still held.
                log.warning("could not release the lock %s; closing its connection", name)
                await conn.invalidate()
                if not isinstance(error, Exception):
                    raise
