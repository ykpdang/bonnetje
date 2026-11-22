"""Password hashing with argon2id, and the rules a new password must meet.

Each hash takes tens of milliseconds of CPU time and 64 MiB of memory. Request handlers
use hash_password_async and verify_password_async, which run the work in a worker thread,
so the event loop keeps serving other requests, and run at most MAX_PARALLEL_HASHES at a
time per event loop, so a flood of logins cannot use up the memory.
"""

import asyncio
from collections.abc import Iterable
from weakref import WeakKeyDictionary

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_CHARS = 12
# Hashing cost grows with the length, so a very long password is refused instead.
MAX_PASSWORD_CHARS = 256
MAX_PARALLEL_HASHES = 2

_hasher = PasswordHasher()
_limits: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()

# Verified against when no account matches, so an unknown name takes as long as a wrong
# password.
DUMMY_HASH = _hasher.hash("bonnetje-no-such-account")

# Common passwords that are long enough to pass the length rule. Compared in lower case.
COMMON_PASSWORDS = frozenset(
    {
        "000000000000",
        "111111111111",
        "112233445566",
        "121212121212",
        "123123123123",
        "123412341234",
        "123456123456",
        "1234567890-=",
        "123456789012",
        "1234567890123",
        "12345678901234",
        "123456789123",
        "1234567891011",
        "123456789abc",
        "123456789qwe",
        "1234qwerasdf",
        "1q2w3e4r5t6y",
        "1qaz2wsx3edc",
        "1qazxsw23edc",
        "987654321012",
        "aaaaaaaaaaaa",
        "abc123abc123",
        "abcd1234abcd",
        "abcdefghijkl",
        "abcdefghijklm",
        "adminadmin123",
        "administrator",
        "albertheijn1",
        "albertheijn123",
        "asdfghjkl123",
        "baseball1234",
        "bonnetje1234",
        "changeme1234",
        "letmein12345",
        "football1234",
        "iloveyou1234",
        "iloveyou123456",
        "monkey123456",
        "passw0rd1234",
        "password1234",
        "password12345",
        "password123456",
        "password!234",
        "password1!23",
        "passwordpassword",
        "princess1234",
        "q1w2e3r4t5y6",
        "qazwsxedcrfv",
        "qwerty123456",
        "qwerty1234567",
        "qwertyqwerty",
        "qwertyuiop12",
        "qwertyuiop123",
        "qwertyuiopas",
        "sunshine1234",
        "superman1234",
        "trustno11234",
        "welcome12345",
        "welcome123456",
        "wachtwoord12",
        "wachtwoord123",
        "wachtwoord1234",
        "zaq12wsxcde3",
        "zxcvbnm12345",
        "zxcvbnmasdfg",
    }
)


def hash_password(password: str) -> str:
    """Hash a password with argon2id and a random salt.

    :param password: The password.
    :return: The encoded hash, which holds the parameters and the salt.
    """
    return _hasher.hash(password)


def verify_password(encoded: str, password: str) -> tuple[bool, bool]:
    """Check a password against a stored hash.

    :param encoded: The stored hash.
    :param password: The password to check.
    :return: Whether it matches, and whether the hash should be replaced because it was
        made with weaker parameters than the current ones.
    """
    try:
        _hasher.verify(encoded, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False
    return True, _hasher.check_needs_rehash(encoded)


def _limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = _limits.get(loop)
    if limit is None:
        limit = _limits[loop] = asyncio.Semaphore(MAX_PARALLEL_HASHES)
    return limit


async def hash_password_async(password: str) -> str:
    """Hash a password in a worker thread, waiting for a free hashing slot first.

    :param password: The password.
    :return: The encoded hash.
    """
    async with _limit():
        return await asyncio.to_thread(hash_password, password)


async def verify_password_async(encoded: str, password: str) -> tuple[bool, bool]:
    """Check a password in a worker thread, waiting for a free hashing slot first.

    :param encoded: The stored hash.
    :param password: The password to check.
    :return: Whether it matches, and whether the hash should be replaced.
    """
    async with _limit():
        return await asyncio.to_thread(verify_password, encoded, password)


def password_problem(password: str, names: Iterable[str | None] = ()) -> str | None:
    """Return why a new password is refused, or None when it is acceptable.

    :param password: The new password.
    :param names: The account's username, email and display name; the password may not be
        one of them.
    :return: password_too_short, password_too_long, password_too_common,
        password_matches_name, or None.
    """
    if len(password) < MIN_PASSWORD_CHARS:
        return "password_too_short"
    if len(password) > MAX_PASSWORD_CHARS:
        return "password_too_long"
    folded = password.casefold()
    if folded in COMMON_PASSWORDS or len(set(folded)) == 1:
        return "password_too_common"
    if any(name and folded == name.casefold() for name in names):
        return "password_matches_name"
    return None
