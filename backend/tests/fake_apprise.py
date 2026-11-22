"""A stand-in for Apprise that records messages instead of sending them."""

import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from bonnetje.notify import sender

BAD_MARK = "bad-"
FAIL_MARK = "fail-"
RAISE_MARK = "raise-"


class FakeApprise:
    """Accepts any URL but one containing bad-. Like Apprise, it reads several URLs from one
    string when they are separated by white space or commas.

    A URL containing fail- is refused when sending and one containing raise-
    raises an error whose text repeats the URL, the way a careless library might.
    Everything else is recorded in sent as (url, title, body).
    """

    sent: list[tuple[str, str, str]] = []
    attempts: list[str] = []

    def __init__(self) -> None:
        self.urls: list[str] = []

    def __iter__(self) -> Iterator[object]:
        return iter([SimpleNamespace(schema=url.partition("://")[0]) for url in self.urls])

    def add(self, url: str) -> bool:
        parts = [part for part in re.split(r"[\s,]+", url) if part]
        if BAD_MARK in url or not parts:
            return False
        self.urls.extend(parts)
        return True

    def notify(self, body: str, title: str = "", **_: Any) -> bool:
        delivered = bool(self.urls)
        for url in self.urls:
            FakeApprise.attempts.append(url)
            if RAISE_MARK in url:
                raise RuntimeError(f"could not post to {url}")
            if FAIL_MARK in url:
                delivered = False
                continue
            FakeApprise.sent.append((url, title, body))
        return delivered


@pytest.fixture
def fake_apprise(monkeypatch: pytest.MonkeyPatch) -> type[FakeApprise]:
    """Replace Apprise in the sender and start with nothing recorded."""
    FakeApprise.sent = []
    FakeApprise.attempts = []
    monkeypatch.setattr(sender, "new_apprise", FakeApprise)
    return FakeApprise
