import asyncio
import threading
import time

import pytest
from argon2 import PasswordHasher

from bonnetje import passwords
from bonnetje.passwords import (
    MAX_PASSWORD_CHARS,
    MIN_PASSWORD_CHARS,
    hash_password,
    password_problem,
    verify_password,
)


def test_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "correct horse battery staple") == (True, False)
    assert verify_password(hashed, "correct horse battery stapler") == (False, False)


def test_garbage_hash_does_not_verify() -> None:
    assert verify_password("not-a-hash", "whatever password") == (False, False)


def test_weaker_hash_needs_rehash() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("a long password here")
    assert verify_password(weak, "a long password here") == (True, True)


@pytest.mark.parametrize(
    ("password", "names", "problem"),
    [
        ("x" * (MIN_PASSWORD_CHARS - 1), (), "password_too_short"),
        ("x" * (MAX_PASSWORD_CHARS + 1), (), "password_too_long"),
        ("password1234", (), "password_too_common"),
        ("PASSWORD1234", (), "password_too_common"),
        ("123456789012", (), "password_too_common"),
        ("annabelle-smith", ("Annabelle-Smith", None), "password_matches_name"),
        ("anna@example.com", ("anna", "anna@example.com"), "password_matches_name"),
        ("aaaaaaaaaaaaaaa", (), "password_too_common"),
        ("a quiet orange bicycle", ("anna",), None),
        ("x" * MIN_PASSWORD_CHARS + "y", (), None),
    ],
)
def test_password_rules(password: str, names: tuple[str | None, ...], problem: str | None) -> None:
    assert password_problem(password, names) == problem


class SlowHasher:
    """Stands in for argon2: sleeps like a blocking hash and records where and how often."""

    def __init__(self) -> None:
        self.threads: set[int] = set()
        self.running = 0
        self.most_running = 0
        self.lock = threading.Lock()

    def _work(self) -> None:
        with self.lock:
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        self.threads.add(threading.get_ident())
        time.sleep(0.2)
        with self.lock:
            self.running -= 1

    def hash(self, password: str) -> str:
        self._work()
        return "hashed"

    def verify(self, encoded: str, password: str) -> bool:
        self._work()
        return True

    def check_needs_rehash(self, encoded: str) -> bool:
        return False


async def test_hashing_runs_in_threads_without_blocking_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slow = SlowHasher()
    monkeypatch.setattr(passwords, "_hasher", slow)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        results = await asyncio.gather(
            passwords.hash_password_async("a"),
            passwords.verify_password_async("x", "b"),
            passwords.hash_password_async("c"),
            passwords.verify_password_async("y", "d"),
        )
    finally:
        ticker.cancel()
    assert results == ["hashed", (True, False), "hashed", (True, False)]
    assert threading.get_ident() not in slow.threads
    # Four 0.2 s hashes, two at a time, take about 0.4 s; the loop kept ticking meanwhile.
    assert ticks >= 10
    assert slow.most_running == passwords.MAX_PARALLEL_HASHES
