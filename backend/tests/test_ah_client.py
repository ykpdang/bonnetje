import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah.client import (
    BACKOFF_SECONDS,
    EXCHANGE_ATTEMPTS,
    EXCHANGE_TIMEOUT_SECONDS,
    MAX_JITTER_SECONDS,
    AHAuthError,
    AHClient,
    AHError,
    AHGraphQLError,
    AHUnavailable,
    RateLimiter,
    TokenSet,
)
from bonnetje.ah.queries import build_aliased_query, build_convert_query, login_url
from bonnetje.config import Settings

TOKEN_URL = "https://api.ah.nl/mobile-auth/v1/auth/token"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
GRAPHQL_URL = "https://api.ah.nl/graphql"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
        ah_request_jitter=0,
        ah_request_pauses=False,
    )


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return recorded


def make_client(settings: Settings, access_token: str | None = None) -> AHClient:
    return AHClient(
        settings,
        access_token=access_token,
        limiter=RateLimiter(settings.ah_requests_per_second, jitter=0, pauses=False),
    )


@respx.mock
async def test_sends_ah_headers(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, access_token="t")
    await client.graphql("query { x }")
    headers = route.calls.last.request.headers
    assert headers["user-agent"].startswith("Appie/9.28 (iPhone")
    assert headers["x-client-name"] == "appie-ios"
    assert headers["x-client-version"] == "9.28"
    assert headers["x-application"] == "AHWEBSHOP"
    assert headers["content-type"] == "application/json"
    assert headers["accept"] == "application/json"
    assert headers["authorization"] == "Bearer t"
    await client.aclose()


@respx.mock
async def test_no_authorization_without_token(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(TOKEN_URL).respond(
        200, json={"access_token": "a", "refresh_token": "r", "expires_in": 10}
    )
    client = make_client(settings)
    await client.exchange_code("c")
    assert "authorization" not in route.calls.last.request.headers
    await client.aclose()


@respx.mock
async def test_exchange_code_posts_client_id(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(TOKEN_URL).respond(
        200,
        json={
            "access_token": "a",
            "refresh_token": "r",
            "expires_in": 604798,
            "member_id": "42",
        },
    )
    client = make_client(settings)
    tokens = await client.exchange_code("c")
    assert json.loads(route.calls.last.request.content) == {"clientId": "appie-ios", "code": "c"}
    assert tokens.access_token == "a"
    assert tokens.refresh_token == "r"
    assert tokens.member_id == "42"
    elapsed = (tokens.expires_at - datetime.now(UTC)).total_seconds()
    assert abs(elapsed - 604798) < 5
    await client.aclose()


@respx.mock
async def test_refresh_returns_rotated_token(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(REFRESH_URL).respond(
        200, json={"access_token": "a2", "refresh_token": "r2", "expires_in": 100}
    )
    client = make_client(settings)
    tokens = await client.refresh("r1")
    assert json.loads(route.calls.last.request.content) == {
        "clientId": "appie-ios",
        "refreshToken": "r1",
    }
    assert tokens.refresh_token == "r2"
    assert tokens.member_id is None
    await client.aclose()


@respx.mock
async def test_token_requests_send_no_access_token(settings: Settings, sleeps: list[float]) -> None:
    tokens = {"access_token": "a2", "refresh_token": "r2", "expires_in": 100}
    refresh = respx.post(REFRESH_URL).respond(200, json=tokens)
    exchange = respx.post(TOKEN_URL).respond(200, json=tokens)
    graphql = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, access_token="old")
    await client.refresh("r1")
    await client.exchange_code("c")
    await client.graphql("{ x }")
    assert "Authorization" not in refresh.calls.last.request.headers
    assert "Authorization" not in exchange.calls.last.request.headers
    assert graphql.calls.last.request.headers["Authorization"] == "Bearer old"
    await client.aclose()


@respx.mock
async def test_invalid_token_raises_auth_error(settings: Settings, sleeps: list[float]) -> None:
    respx.post(REFRESH_URL).respond(
        401,
        json={
            "message": "Refresh token is invalid or has expired",
            "status": 401,
            "reason": "INVALID_TOKEN",
        },
    )
    client = make_client(settings)
    with pytest.raises(AHAuthError):
        await client.refresh("secret-refresh-token")
    assert len(respx.calls) == 1
    await client.aclose()


@respx.mock
async def test_error_text_has_no_tokens(settings: Settings, sleeps: list[float]) -> None:
    respx.get("https://api.ah.nl/x").respond(500, text="body with secret-access-token")
    client = make_client(settings, access_token="secret-access-token")
    with pytest.raises(AHError) as info:
        await client.get_json("/x")
    assert "secret-access-token" not in str(info.value)
    await client.aclose()


@respx.mock
async def test_graphql_errors_raise(settings: Settings, sleeps: list[float]) -> None:
    respx.post(GRAPHQL_URL).respond(200, json={"errors": [{"message": "boom"}]})
    client = make_client(settings)
    with pytest.raises(AHGraphQLError, match="boom"):
        await client.graphql("query { x }")
    await client.aclose()


@respx.mock
async def test_graphql_returns_data(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {"a": 1}})
    client = make_client(settings)
    assert await client.graphql("query($i: Int) { x }", {"i": 1}) == {"a": 1}
    assert json.loads(route.calls.last.request.content) == {
        "query": "query($i: Int) { x }",
        "variables": {"i": 1},
    }
    await client.aclose()


@respx.mock
async def test_get_json_passes_params(settings: Settings, sleeps: list[float]) -> None:
    route = respx.get("https://api.ah.nl/things").respond(200, json=[1, 2])
    client = make_client(settings)
    assert await client.get_json("/things", [("a", "1"), ("a", "2")]) == [1, 2]
    assert route.calls.last.request.url.query == b"a=1&a=2"
    await client.aclose()


@respx.mock
async def test_retries_5xx_then_succeeds(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(GRAPHQL_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(503),
            httpx.Response(200, json={"data": {"ok": True}}),
        ]
    )
    client = make_client(settings)
    assert await client.graphql("query { x }") == {"ok": True}
    assert route.call_count == 3
    await client.aclose()


@respx.mock
async def test_retries_timeout_and_429(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(GRAPHQL_URL).mock(
        side_effect=[
            httpx.ReadTimeout("slow"),
            httpx.Response(429),
            httpx.Response(200, json={"data": {}}),
        ]
    )
    client = make_client(settings)
    assert await client.graphql("query { x }") == {}
    assert route.call_count == 3
    await client.aclose()


@respx.mock
async def test_gives_up_after_4_attempts(settings: Settings, sleeps: list[float]) -> None:
    route = respx.post(GRAPHQL_URL).respond(503)
    client = make_client(settings)
    with pytest.raises(AHError):
        await client.graphql("query { x }")
    assert route.call_count == 4
    await client.aclose()


@respx.mock
async def test_gives_up_unavailable(settings: Settings, sleeps: list[float]) -> None:
    respx.post(GRAPHQL_URL).respond(503)
    client = make_client(settings)
    with pytest.raises(AHUnavailable):
        await client.graphql("query { x }")
    await client.aclose()


@respx.mock
async def test_exchange_code_tries_less_with_short_timeout(
    settings: Settings, sleeps: list[float]
) -> None:
    route = respx.post(TOKEN_URL).respond(503)
    client = make_client(settings)
    with pytest.raises(AHUnavailable):
        await client.exchange_code("c")
    assert route.call_count == EXCHANGE_ATTEMPTS
    assert route.calls.last.request.extensions["timeout"]["read"] == EXCHANGE_TIMEOUT_SECONDS
    worst_case = EXCHANGE_ATTEMPTS * EXCHANGE_TIMEOUT_SECONDS + sum(
        backoff + MAX_JITTER_SECONDS for backoff in BACKOFF_SECONDS[: EXCHANGE_ATTEMPTS - 1]
    )
    assert worst_case < 30
    await client.aclose()


@respx.mock
async def test_exchange_code_rejection_is_not_unavailable(
    settings: Settings, sleeps: list[float]
) -> None:
    respx.post(TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    client = make_client(settings)
    with pytest.raises(AHError) as caught:
        await client.exchange_code("c")
    assert not isinstance(caught.value, AHUnavailable)
    await client.aclose()


@respx.mock
async def test_rate_limit_spacing(settings: Settings, sleeps: list[float]) -> None:
    respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings)
    for _ in range(3):
        await client.graphql("query { x }")
    assert sum(sleeps) >= 1.0
    await client.aclose()


@respx.mock
async def test_clients_share_default_limiter(settings: Settings, sleeps: list[float]) -> None:
    respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    first = AHClient(settings)
    second = AHClient(settings)
    for client in (first, second, first, second):
        await client.graphql("query { x }")
    assert sum(sleeps) >= 1.0
    await first.aclose()
    await second.aclose()


def test_reprs_hide_tokens(settings: Settings) -> None:
    tokens = TokenSet("secret-access", "secret-refresh", datetime.now(UTC), "42")
    client = make_client(settings, access_token="secret-access")
    for text in (repr(tokens), str(tokens), repr(client)):
        assert "secret-access" not in text
        assert "secret-refresh" not in text
    assert "42" in repr(tokens)


def test_build_convert_query() -> None:
    assert (
        build_convert_query([5, 7])
        == "query { c0: productConvertId(sourceId: 5) c1: productConvertId(sourceId: 7) }"
    )


def test_build_aliased_query() -> None:
    assert build_aliased_query("p(id: {id})", [1, 2], "p") == "query { p0: p(id: 1) p1: p(id: 2) }"


def test_login_url(settings: Settings) -> None:
    assert login_url(settings, "ios") == (
        "https://login.ah.nl/secure/oauth/authorize"
        "?client_id=appie-ios&redirect_uri=appie://login-exit&response_type=code"
    )
    assert login_url(settings, "android") == (
        "https://login.ah.nl/secure/oauth/authorize"
        "?client_id=appie-android&redirect_uri=appie://login-exit&response_type=code"
        "&theme=LIGHT"
    )
