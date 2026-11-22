"""Login throttling: a lock per account, and a growing delay per client address.

Account keys. A login attempt is counted for its account before the password is checked,
in one statement that also refuses the attempt while the account is locked. The first few
attempts are free; after that each counted attempt locks the account for twice as long as
the one before, up to a cap. Concurrent attempts are counted one after another, so a burst
of parallel requests gets no more past the lock than the same requests sent one by one. A
successful login clears the count. A name that matches no account is throttled the same
way under a key made from the normalised name, so neither the answer nor its timing tells
whether the account exists.

Address keys. Every attempt from a client address is counted when it arrives. Past the free
attempts, each request from the address waits before it is handled, twice as long per
attempt up to a short cap. An address is never locked: when many people share one address
(behind a wrongly configured proxy, say), failed logins make all of them wait up to the cap
on every attempt, but nobody is locked out. A successful login takes its own attempt off
the count. Registration, password links, setup and password changes count per address too.

A count is forgotten after a while without attempts: a day for accounts, an hour for
addresses. The counts live in login_throttle, so every api process shares them.
"""

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address, ip_address, ip_network
from uuid import UUID

from sqlalchemy import delete, func, select, text, update

from bonnetje.db.engine import system_session
from bonnetje.db.models import LoginThrottle

# Waits go through this name, so tests can replace it.
sleep = asyncio.sleep


@dataclass(frozen=True)
class Rule:
    """How a kind of key is throttled.

    :param free: Attempts allowed before the first lock or wait.
    :param base_seconds: Length of the first lock or wait.
    :param cap_seconds: Longest lock or wait.
    :param forget_after: Time without attempts after which the count starts again.
    """

    free: int
    base_seconds: int
    cap_seconds: int
    forget_after: timedelta

    def lock_seconds(self, attempts: int) -> int:
        """Return how long a key is locked, or a request waits, after a number of attempts.

        :param attempts: Attempts counted so far, including the latest one.
        :return: Seconds; 0 while the attempts are still free.
        """
        if attempts <= self.free:
            return 0
        return min(self.cap_seconds, self.base_seconds * 2 ** (attempts - self.free - 1))


ACCOUNT = Rule(free=5, base_seconds=1, cap_seconds=15 * 60, forget_after=timedelta(days=1))
ADDRESS = Rule(free=20, base_seconds=1, cap_seconds=10, forget_after=timedelta(hours=1))

_COUNT = (
    "insert into login_throttle as t (key, failures, last_failure_at)"
    " values (:key, 1, now())"
    " on conflict (key) do update set"
    "  failures = case when t.last_failure_at < :forget then 1 else t.failures + 1 end,"
    "  last_failure_at = now()"
)
# Counts an attempt unless the key is locked; a locked key returns no row.
_RESERVE = (
    _COUNT + ", locked_until = null"
    " where t.locked_until is null or t.locked_until <= now()"
    " returning failures"
)


def account_key(user_id: UUID) -> str:
    """Return the throttle key of an account.

    :param user_id: The user.
    :return: The key.
    """
    return f"account:{user_id}"


def name_key(normalized_name: str) -> str:
    """Return the throttle key of a login name that matches no account.

    :param normalized_name: The name as bonnetje.login_names normalises it.
    :return: The key; it holds a hash, not the name.
    """
    return f"name:{hashlib.sha256(normalized_name.encode()).hexdigest()}"


def address_key(address: str | None) -> str:
    """Return the throttle key of a client address.

    An IPv6 client counts as its whole /64, which one client usually controls, and an
    IPv4-mapped IPv6 address counts as the IPv4 address.

    :param address: The client's IP address, or None when unknown.
    :return: The key.
    """
    if not address:
        return "ip:unknown"
    try:
        parsed = ip_address(address)
    except ValueError:
        return f"ip:{address}"
    if isinstance(parsed, IPv6Address):
        if parsed.ipv4_mapped is not None:
            return f"ip:{parsed.ipv4_mapped}"
        return f"ip:{ip_network(f'{parsed}/64', strict=False)}"
    return f"ip:{parsed}"


def _seconds_until(until: datetime | None) -> int:
    if until is None:
        return 1
    return max(1, int((until - datetime.now(UTC)).total_seconds() + 0.999))


async def reserve(key: str) -> int:
    """Count a login attempt for an account or name key, unless the key is locked.

    The count and the check are one statement, so concurrent attempts are counted one after
    another. When the count runs past the free attempts, the key is locked from now on;
    the attempt that caused it still goes ahead.

    :param key: An account or name key.
    :return: 0 when the attempt is counted and may go ahead; otherwise the whole seconds,
        rounded up, that the key stays locked.
    """
    async with system_session() as session:
        attempts = (
            await session.execute(
                text(_RESERVE),
                {"key": key, "forget": datetime.now(UTC) - ACCOUNT.forget_after},
            )
        ).scalar_one_or_none()
        if attempts is None:
            until = await session.scalar(
                select(LoginThrottle.locked_until).where(LoginThrottle.key == key)
            )
            return _seconds_until(until)
        seconds = ACCOUNT.lock_seconds(attempts)
        if seconds:
            await session.execute(
                update(LoginThrottle)
                .where(LoginThrottle.key == key)
                .values(locked_until=func.now() + timedelta(seconds=seconds))
            )
    return 0


async def slow_down(key: str) -> None:
    """Count a request from a client address, and wait when the address is past its free
    attempts.

    :param key: An address key.
    """
    async with system_session() as session:
        attempts = (
            await session.execute(
                text(_COUNT + " returning failures"),
                {"key": key, "forget": datetime.now(UTC) - ADDRESS.forget_after},
            )
        ).scalar_one()
    seconds = ADDRESS.lock_seconds(attempts)
    if seconds:
        await sleep(seconds)


async def release(key: str) -> None:
    """Take one attempt off the count of a key.

    :param key: The throttle key.
    """
    async with system_session() as session:
        await session.execute(
            update(LoginThrottle)
            .where(LoginThrottle.key == key)
            .values(failures=func.greatest(LoginThrottle.failures - 1, 0))
        )


async def clear(key: str) -> None:
    """Forget the attempts and the lock of a key.

    :param key: The throttle key.
    """
    async with system_session() as session:
        await session.execute(delete(LoginThrottle).where(LoginThrottle.key == key))
