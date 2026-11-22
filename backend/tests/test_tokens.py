"""Token refresh: the account lock, one refresh per rejection, and how failures are kept."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHAuthError, AHClient, AHError, RateLimiter, TokenSet
from bonnetje.config import Settings, get_settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import AhAccount
from bonnetje.rebuild import check_ah
from bonnetje.sync import lock as lock_module
from bonnetje.sync import refetch
from bonnetje.sync.estimate_command import estimate_for_user
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.receipts import sync_account
from bonnetje.sync.tokens import (
    LoginExpired,
    RefreshFailed,
    authorized_client,
    link_account,
)

MakeUser = Callable[[str], Awaitable[UUID]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
NOW = datetime.now(UTC)
# Token-shaped values, as AH's are, so the redaction is tested on realistic input.
REFRESH_1 = "0b7c6a51-2f6e-4d0e-9a51-6c1f0e2b9d11"
ACCESS_1 = "5d1e2f3a-4b5c-4d6e-8f70-819203a4b5c6"


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    monkeypatch.setenv("BONNETJE_AH_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(client_module, "MAX_JITTER_SECONDS", 0.0)
    monkeypatch.setattr(lock_module, "LOCK_POLL_SECONDS", 0.05)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


Handler = Callable[[httpx.Request], Awaitable[httpx.Response]]


class FakeAh:
    """AH with an empty receipt list and a refresh endpoint that hands out numbered tokens."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.refreshes: list[str] = []
        self.authorizations: list[str | None] = []
        self.graphql_statuses: list[int] = []
        self.refresh_response: httpx.Response | None = None
        self.before_refresh: Callable[[], Awaitable[None]] | None = None
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)
        router.post(REFRESH_URL).mock(side_effect=self._refresh)

    async def _refresh(self, request: httpx.Request) -> httpx.Response:
        self.refreshes.append(json.loads(request.content)["refreshToken"])
        if self.before_refresh is not None:
            await self.before_refresh()
        if self.refresh_response is not None:
            return self.refresh_response
        number = len(self.refreshes) + 1
        return httpx.Response(
            200,
            json={
                "access_token": f"A{number}",
                "refresh_token": f"R{number}",
                "expires_in": 604798,
            },
        )

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        self.authorizations.append(request.headers.get("Authorization"))
        if self.graphql_statuses:
            return httpx.Response(self.graphql_statuses.pop(0), json={})
        if "posReceiptsPage" in json.loads(request.content)["query"]:
            page = {"pagination": {"offset": 0, "limit": 1, "totalElements": 0}, "posReceipts": []}
            return httpx.Response(200, json={"data": {"posReceiptsPage": page}})
        return httpx.Response(200, json={"data": {}})


@pytest.fixture
def ah() -> Iterator[FakeAh]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAh(router)


@pytest.fixture
def settings() -> Settings:
    return get_settings()


async def linked(
    make_user: MakeUser, settings: Settings, valid: timedelta = timedelta(hours=1)
) -> UUID:
    """Link a user whose access token is due for a refresh unless valid is long."""
    user = await make_user("tokens")
    await link_account(user, TokenSet(ACCESS_1, REFRESH_1, NOW + valid, "member"), settings)
    return user


async def account(user: UUID) -> AhAccount:
    async with user_session(user) as session:
        row = await session.get(AhAccount, user)
    assert row is not None
    return row


async def test_concurrent_syncs_refresh_once_and_both_use_the_new_token(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings)
    waiting = asyncio.Event()

    async def hold_until_the_other_waits() -> None:
        # The second sync is started while the first is inside its refresh.
        waiting.set()
        await asyncio.sleep(0.3)

    ah.before_refresh = hold_until_the_other_waits

    async def second() -> None:
        await waiting.wait()
        await sync_account(user, settings, now=NOW)

    await asyncio.gather(sync_account(user, settings, now=NOW), second())

    assert ah.refreshes == [REFRESH_1]
    assert ah.authorizations and set(ah.authorizations) == {"Bearer A2"}
    state = await account(user)
    assert (decrypt(state.access_token_enc), decrypt(state.refresh_token_enc)) == ("A2", "R2")


async def test_a_task_without_the_lock_cannot_refresh_while_another_holds_it(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings)
    async with account_lock(user):
        with pytest.raises(AccountBusy):
            await check_ah(user, settings, now=NOW)
    assert ah.refreshes == []


async def test_authorized_client_refuses_to_run_without_the_lock(
    make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings)
    with pytest.raises(RuntimeError):
        await authorized_client(user, settings, path="test", now=NOW)


async def test_every_code_path_refreshes_under_the_account_lock(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    held: list[bool] = []
    user: UUID | None = None

    async def lock_is_taken() -> None:
        assert user is not None
        try:
            async with account_lock(user):
                held.append(False)
        except AccountBusy:
            held.append(True)

    ah.before_refresh = lock_is_taken

    async def use_refetch(user: UUID) -> None:
        async with refetch._held_client(user, settings, None, NOW):
            pass

    paths: list[Callable[[UUID], Awaitable[Any]]] = [
        lambda user: sync_account(user, settings, now=NOW),
        lambda user: check_ah(user, settings, now=NOW),
        use_refetch,
        lambda user: estimate_for_user(user, settings, now=NOW),
    ]
    for run in paths:
        user = await linked(make_user, settings)
        await run(user)
    assert held == [True] * len(paths)


async def test_a_rejected_access_token_triggers_exactly_one_refresh(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings, valid=timedelta(days=7))
    ah.graphql_statuses = [401, 401]

    async with account_lock(user):
        client = await authorized_client(user, settings, path="test", now=NOW)
        try:
            with pytest.raises(AHAuthError):
                await client.graphql("query { posReceiptsPage { posReceipts { id } } }")
            # A later rejection in the same client's life does not refresh again.
            ah.graphql_statuses = [401]
            with pytest.raises(AHAuthError):
                await client.graphql("query { posReceiptsPage { posReceipts { id } } }")
        finally:
            await client.aclose()

    assert ah.refreshes == [REFRESH_1]
    assert ah.authorizations == [f"Bearer {ACCESS_1}", "Bearer A2", "Bearer A2"]


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {"message": "Refresh token is invalid or has expired", "reason": "INVALID_TOKEN"}),
        (400, {"error": "invalid_grant", "error_description": "Token revoked"}),
    ],
)
async def test_a_rejected_refresh_token_needs_a_relink(
    ah: FakeAh, make_user: MakeUser, settings: Settings, status: int, body: dict[str, str]
) -> None:
    user = await linked(make_user, settings)
    ah.refresh_response = httpx.Response(status, json=body)

    with pytest.raises(LoginExpired):
        await sync_account(user, settings, now=NOW)

    assert len(ah.refreshes) == 1
    assert ah.authorizations == []
    state = await account(user)
    assert state.status == "needs_relink"
    assert state.last_sync_error is not None
    assert state.last_sync_error.startswith(
        f"AH login expired: AH no longer accepts it (HTTP {status}"
    )
    assert state.refresh_failure is not None
    assert (state.refresh_failure["kind"], state.refresh_failure["status"]) == ("rejected", status)


@pytest.mark.parametrize("failure", ["503", "network"])
async def test_an_unreachable_ah_keeps_the_account_and_retries_next_time(
    ah: FakeAh, make_user: MakeUser, settings: Settings, failure: str
) -> None:
    user = await linked(make_user, settings)
    expires = (await account(user)).access_expires_at
    if failure == "503":
        ah.refresh_response = httpx.Response(503, json={})
    else:

        async def drop() -> None:
            raise httpx.ConnectError("connection refused")

        ah.before_refresh = drop

    with pytest.raises(RefreshFailed):
        await sync_account(user, settings, now=NOW)

    assert len(ah.refreshes) == client_module.MAX_ATTEMPTS
    state = await account(user)
    assert (state.status, state.access_expires_at) == ("ok", expires)
    assert state.last_sync_error is not None
    assert state.last_sync_error.startswith(
        "Could not renew the AH login because AH did not answer"
    )
    assert state.last_sync_error.endswith("It is tried again on the next sync.")
    assert state.refresh_failure is not None
    assert (state.refresh_failure["kind"], state.refresh_failure["path"]) == ("unavailable", "sync")

    ah.refresh_response = None
    ah.before_refresh = None
    await sync_account(user, settings, now=NOW)
    state = await account(user)
    assert (state.status, state.last_sync_error) == ("ok", None)
    assert decrypt(state.access_token_enc) != ACCESS_1


async def test_a_failed_refresh_is_stored_and_logged_without_secrets(
    ah: FakeAh, make_user: MakeUser, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    user = await linked(make_user, settings)
    leaked = "eyJhbGciOiJIUzI1NiJ9.c2VjcmV0LXBheWxvYWQ.c2lnbmF0dXJl"
    ah.refresh_response = httpx.Response(
        401,
        json={
            "reason": "INVALID_TOKEN",
            "message": f"Refresh token {REFRESH_1} was revoked; session {leaked}",
        },
    )
    caplog.set_level(logging.WARNING, logger="bonnetje.sync.tokens")

    with pytest.raises(LoginExpired):
        await sync_account(user, settings, now=NOW)

    state = await account(user)
    assert state.refresh_failed_at is not None
    assert state.refresh_failure == {
        "path": "sync",
        "trigger": "expiry",
        "kind": "rejected",
        "status": 401,
        "code": "INVALID_TOKEN",
        "message": "Refresh token [redacted] was revoked; session [redacted]",
        "earlier": None,
    }
    [record] = [r for r in caplog.records if r.name == "bonnetje.sync.tokens"]
    assert record.levelno == logging.WARNING
    stored = json.dumps(state.refresh_failure) + (state.last_sync_error or "")
    for text in (stored, record.getMessage()):
        for secret in (REFRESH_1, ACCESS_1, leaked):
            assert secret not in text
    assert "INVALID_TOKEN" in record.getMessage()


async def test_a_retried_refresh_records_the_earlier_problem(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings)
    calls = 0

    async def time_out_once() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("slow")
        ah.refresh_response = httpx.Response(401, json={"reason": "INVALID_TOKEN"})

    ah.before_refresh = time_out_once

    with pytest.raises(LoginExpired):
        await sync_account(user, settings, now=NOW)

    state = await account(user)
    assert state.refresh_failure is not None
    assert state.refresh_failure["earlier"] == "timeout"


async def test_a_relink_during_a_refresh_wins(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings)

    async def relink() -> None:
        tokens = TokenSet("A9", "R9", datetime.now(UTC) + timedelta(days=7), "member")
        await link_account(user, tokens, settings)

    ah.before_refresh = relink

    await sync_account(user, settings, now=NOW)

    state = await account(user)
    assert (decrypt(state.access_token_enc), decrypt(state.refresh_token_enc)) == ("A9", "R9")
    assert state.status == "ok"
    assert set(ah.authorizations) == {"Bearer A9"}


async def test_a_relink_since_the_client_was_made_is_used_instead_of_a_refresh(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked(make_user, settings, valid=timedelta(days=7))
    ah.graphql_statuses = [401]

    async with account_lock(user):
        client = await authorized_client(user, settings, path="test", now=NOW)
        try:
            tokens = TokenSet("A9", "R9", datetime.now(UTC) + timedelta(days=7), "member")
            await link_account(user, tokens, settings)
            await client.graphql("query { posReceiptsPage { posReceipts { id } } }")
        finally:
            await client.aclose()

    assert ah.refreshes == []
    assert ah.authorizations == [f"Bearer {ACCESS_1}", "Bearer A9"]


def _client() -> AHClient:
    settings = Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


@respx.mock
async def test_refresh_errors_carry_ahs_code_and_message_without_the_token() -> None:
    respx.post(REFRESH_URL).respond(
        400, json={"error": "invalid_request", "error_description": f"bad {REFRESH_1}"}
    )
    client = _client()
    with pytest.raises(AHError) as caught:
        await client.refresh(REFRESH_1)
    error = caught.value
    assert not isinstance(error, AHAuthError)
    assert (error.status, error.code, error.detail) == (400, "invalid_request", "bad [redacted]")
    assert REFRESH_1 not in str(error)
