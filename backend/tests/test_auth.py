import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from authlib.integrations.starlette_client import (  # pyrefly: ignore[untyped-import]
    StarletteOAuth2App,
)
from fastapi import FastAPI
from joserfc import errors as joserfc_errors
from sqlalchemy import insert

from bonnetje.api.app import create_app
from bonnetje.api.auth import SESSION_COOKIE, complete_login, session_user
from bonnetje.api.deps import ApiError, resolve_scope
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import user_session
from bonnetje.db.models import Household, HouseholdMember

ISSUER = "https://idp.example"
METADATA = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/authorize",
    "token_endpoint": f"{ISSUER}/token",
    "jwks_uri": f"{ISSUER}/jwks",
    "end_session_endpoint": f"{ISSUER}/end-session",
}


async def owner_fetch(owner_url: str, sql: str, *args: object) -> list[Any]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@pytest.fixture
async def dev_app(app_db: None, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    get_settings.cache_clear()
    return create_app(get_settings())


@pytest.fixture
async def oidc_client(app_db: None, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    """A client on an app in OIDC mode, served over https so Secure cookies are sent."""
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "oidc")
    monkeypatch.setenv("BONNETJE_PUBLIC_URL", "https://spend.example")
    monkeypatch.setenv("BONNETJE_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("BONNETJE_OIDC_CLIENT_ID", "bonnetje")
    monkeypatch.setenv("BONNETJE_OIDC_CLIENT_SECRET", "client-secret")
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://spend.example") as client:
        yield client


def fake_token(userinfo: dict[str, str]) -> Any:
    async def _authorize(self: StarletteOAuth2App, request: Any, **kwargs: Any) -> dict[str, Any]:
        return {"access_token": "at", "userinfo": userinfo}

    return _authorize


async def test_dev_login_sets_cookie_and_me_works(dev_app: FastAPI) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://localhost") as client:
        response = await client.get("/auth/login", params={"next": "/"})
        assert response.status_code == 302
        assert response.headers["location"] == "/"
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{SESSION_COOKIE}=")
        assert "HttpOnly" in cookie
        assert "samesite=lax" in cookie.lower()
        assert "Secure" not in cookie
        assert f"Max-Age={30 * 86400}" in cookie

        me = await client.get("/api/me")
        assert me.status_code == 200
        body = me.json()
        assert body["display_name"] == "Dev user"
        assert body["households"] == []
        UUID(body["id"])


@pytest.mark.parametrize(
    ("next_value", "expected"),
    [
        ("/receipts?from=2026-11-01", "/receipts?from=2026-11-01"),
        ("//evil.example/x", "/"),
        ("https://evil.example/", "/"),
        ("/\\evil.example", "/"),
        ("/\t/evil.example", "/"),
        ("receipts", "/"),
    ],
)
async def test_login_next_must_be_relative_path(dev_app: FastAPI, next_value: str, expected: str) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://localhost") as client:
        response = await client.get("/auth/login", params={"next": next_value})
    assert response.status_code == 302
    assert response.headers["location"] == expected


async def test_api_requires_session(dev_app: FastAPI) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://localhost") as client:
        response = await client.get("/api/me")
        assert response.status_code == 401
        assert response.json()["detail"] == "not_authenticated"

        client.cookies.set(SESSION_COOKIE, "not-a-real-token")
        response = await client.get("/api/me")
        assert response.status_code == 401
        assert response.json() == {"detail": "not_authenticated", "message": "Not authenticated"}


async def test_csrf_required_on_post(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/households", json={"name": "Home"}, headers={"X-Requested-With": "other"})
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf"

    del api_client.headers["X-Requested-With"]
    response = await api_client.post("/api/households", json={"name": "Home"})
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf"


async def test_csrf_checked_before_session(dev_app: FastAPI) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://localhost") as client:
        response = await client.post("/api/households", json={"name": "Home"})
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf"


async def test_expired_session_rejected(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    assert (await api_client.get("/api/me")).status_code == 200

    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() - interval '1 minute' where token_hash = $1",
        token_hash(token),
    )
    response = await api_client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "not_authenticated"
    rows = await owner_fetch(owner_url, "select 1 from web_session where token_hash = $1", token_hash(token))
    assert rows == []


async def test_session_row_stores_only_hash(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    rows = await owner_fetch(
        owner_url,
        "select token_hash, expires_at - now() as left from web_session where token_hash = $1",
        token_hash(token),
    )
    assert len(rows) == 1
    assert timedelta(days=29, hours=23) < rows[0]["left"] <= timedelta(days=30)
    leaked = await owner_fetch(owner_url, "select 1 from web_session where token_hash = $1", token)
    assert leaked == []


async def session_expiry(owner_url: str, token: str) -> Any:
    rows = await owner_fetch(owner_url, "select expires_at from web_session where token_hash = $1", token_hash(token))
    return rows[0]["expires_at"]


async def test_session_renews_when_used_after_a_day(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() + interval '10 days' where token_hash = $1",
        token_hash(token),
    )

    response = await api_client.get("/api/me")

    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert f"{SESSION_COOKIE}={token}" in cookie
    assert "Max-Age=2592000" in cookie
    assert "HttpOnly" in cookie
    expires_at = await session_expiry(owner_url, token)
    assert abs(expires_at - (datetime.now(UTC) + timedelta(days=30))) < timedelta(minutes=1)


async def make_renewal_due(owner_url: str, token: str) -> None:
    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() + interval '10 days' where token_hash = $1",
        token_hash(token),
    )


async def test_renewed_cookie_reaches_routes_with_their_own_response(
    api_client: httpx.AsyncClient, owner_url: str
) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await make_renewal_due(owner_url, token)

    response = await api_client.delete("/api/ah-account")

    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert f"{SESSION_COOKIE}={token}" in cookie
    assert "Max-Age=2592000" in cookie


async def test_renewed_cookie_reaches_error_responses(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await make_renewal_due(owner_url, token)

    response = await api_client.get("/api/receipts/999999999")

    assert response.status_code == 404
    assert f"{SESSION_COOKIE}={token}" in response.headers["set-cookie"]


async def test_renewal_does_not_undo_a_deleted_session_cookie(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await make_renewal_due(owner_url, token)
    me = (await api_client.get("/api/me")).json()
    await make_renewal_due(owner_url, token)

    response = await api_client.request("DELETE", "/api/account", json={"confirm": me["email"] or me["display_name"]})

    assert response.status_code == 204
    cookies = response.headers.get_list("set-cookie")
    assert [cookie for cookie in cookies if cookie.startswith(f"{SESSION_COOKIE}=")] == [
        cookie for cookie in cookies if cookie.startswith(f'{SESSION_COOKIE}=""')
    ]
    assert len(cookies) >= 1


async def test_session_used_within_a_day_is_not_written(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    before = await session_expiry(owner_url, token)

    response = await api_client.get("/api/me")

    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    assert await session_expiry(owner_url, token) == before


async def test_parallel_requests_renew_once(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() + interval '10 days' where token_hash = $1",
        token_hash(token),
    )

    responses = await asyncio.gather(*(api_client.get("/api/me") for _ in range(8)))

    assert [response.status_code for response in responses] == [200] * 8
    assert sum("set-cookie" in response.headers for response in responses) == 1


async def test_renewal_uses_the_saved_days(
    clear_app_settings: None, api_client: httpx.AsyncClient, owner_url: str
) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await owner_fetch(owner_url, "update instance_setting set session_days = 7")
    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() + interval '3 days' where token_hash = $1",
        token_hash(token),
    )

    response = await api_client.get("/api/me")

    assert response.status_code == 200
    assert "Max-Age=604800" in response.headers["set-cookie"]
    expires_at = await session_expiry(owner_url, token)
    assert abs(expires_at - (datetime.now(UTC) + timedelta(days=7))) < timedelta(minutes=1)


@pytest.mark.parametrize(("left", "renewed"), [("11 hours", True), ("23 hours", False)])
async def test_one_day_sessions_renew_after_half_a_day(
    clear_app_settings: None, api_client: httpx.AsyncClient, owner_url: str, left: str, renewed: bool
) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await owner_fetch(owner_url, "update instance_setting set session_days = 1")
    await owner_fetch(
        owner_url,
        f"update web_session set expires_at = now() + interval '{left}' where token_hash = $1",
        token_hash(token),
    )

    response = await api_client.get("/api/me")

    assert response.status_code == 200
    assert ("set-cookie" in response.headers) is renewed


async def test_expired_session_is_not_renewed(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    await owner_fetch(
        owner_url,
        "update web_session set expires_at = now() - interval '1 second' where token_hash = $1",
        token_hash(token),
    )

    response = await api_client.get("/api/me")

    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    rows = await owner_fetch(owner_url, "select 1 from web_session where token_hash = $1", token_hash(token))
    assert rows == []


async def test_logout_deletes_session(api_client: httpx.AsyncClient, owner_url: str) -> None:
    token = api_client.cookies[SESSION_COOKIE]
    refused = await api_client.post("/auth/logout", headers={"X-Requested-With": "x"})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "csrf"

    response = await api_client.post("/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"redirect": "/"}
    assert f'{SESSION_COOKIE}=""' in response.headers["set-cookie"]
    rows = await owner_fetch(owner_url, "select 1 from web_session where token_hash = $1", token_hash(token))
    assert rows == []

    api_client.cookies.set(SESSION_COOKIE, token)
    assert (await api_client.get("/api/me")).status_code == 401


def test_dev_mode_refuses_public_host() -> None:
    settings = Settings(auth_mode="dev", public_url="https://x.example")  # pyrefly: ignore[missing-argument]
    with pytest.raises(RuntimeError):
        create_app(settings)


@pytest.mark.parametrize("url", ["http://localhost:5173", "http://127.0.0.1:8000"])
def test_dev_mode_allows_local_host(url: str) -> None:
    create_app(Settings(auth_mode="dev", public_url=url))  # pyrefly: ignore[missing-argument]


def test_some_login_method_required() -> None:
    with pytest.raises(RuntimeError, match="No login method"):
        create_app(Settings(auth_mode="normal", auth_local=False))  # pyrefly: ignore[missing-argument]


def test_oidc_needs_issuer_and_client() -> None:
    with pytest.raises(RuntimeError, match="BONNETJE_OIDC_ISSUER is missing"):
        create_app(Settings(oidc_client_id="c"))  # pyrefly: ignore[missing-argument]


def test_oidc_is_read_as_normal_mode() -> None:
    settings = Settings(auth_mode="oidc")  # pyrefly: ignore[missing-argument, bad-argument-type]
    assert settings.auth_mode == "normal"
    assert settings.local_enabled
    assert not settings.oidc_enabled


async def test_complete_login_reuses_user(app_db: None) -> None:
    first = await complete_login("https://idp.test", "same-subject", "a@b", "A", session_days=30)
    second = await complete_login("https://idp.test", "same-subject", "a@b", "A again", session_days=30)
    assert first != second
    first_user = await session_user(first)
    assert first_user is not None
    assert first_user == await session_user(second)


async def test_oidc_callback_creates_user(
    oidc_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_url: str
) -> None:
    monkeypatch.setattr(
        StarletteOAuth2App,
        "authorize_access_token",
        fake_token({"sub": "s1", "email": "a@b", "name": "A"}),
    )
    response = await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 302
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "Secure" in cookie
    assert "HttpOnly" in cookie

    me = (await oidc_client.get("/api/me")).json()
    assert me["display_name"] == "A"
    assert me["email"] == "a@b"
    rows = await owner_fetch(
        owner_url,
        "select id from app_user where oidc_issuer = $1 and oidc_subject = 's1'",
        ISSUER,
    )
    assert [str(row["id"]) for row in rows] == [me["id"]]


@pytest.mark.parametrize(
    ("userinfo", "expected"),
    [
        ({"sub": "s2", "preferred_username": "anna", "email": "anna@b"}, "anna"),
        ({"sub": "s3", "email": "only@b"}, "only@b"),
    ],
)
async def test_oidc_display_name_fallbacks(
    oidc_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    userinfo: dict[str, str],
    expected: str,
) -> None:
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token(userinfo))
    await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert (await oidc_client.get("/api/me")).json()["display_name"] == expected


@respx.mock
async def test_oidc_login_uses_pkce_and_keeps_next(
    oidc_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get(f"{ISSUER}/.well-known/openid-configuration").respond(json=METADATA)
    response = await oidc_client.get("/auth/login", params={"next": "/receipts"})
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/authorize"
    query = parse_qs(location.query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid email profile"]
    assert query["redirect_uri"] == ["https://spend.example/auth/callback"]
    assert query["client_id"] == ["bonnetje"]

    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token({"sub": "s4", "name": "N"}))
    callback = await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert callback.headers["location"] == "/receipts"


def failing_token(error: Exception) -> Any:
    async def _authorize(self: StarletteOAuth2App, request: Any, **kwargs: Any) -> dict[str, Any]:
        raise error

    return _authorize


@pytest.mark.parametrize(
    "error",
    [
        joserfc_errors.BadSignatureError(),
        joserfc_errors.InvalidClaimError("iss"),
        joserfc_errors.DecodeError(),
        httpx.ConnectError("idp down"),
    ],
    ids=["bad-signature", "wrong-issuer", "decode", "network"],
)
async def test_oidc_callback_token_failures_are_login_failed(
    oidc_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", failing_token(error))
    response = await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 400
    assert response.json()["detail"] == "login_failed"
    assert SESSION_COOKIE not in response.headers.get("set-cookie", "")


async def test_oidc_callback_needs_id_token(oidc_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_id_token(self: StarletteOAuth2App, request: Any, **kwargs: Any) -> dict[str, Any]:
        return {"access_token": "at"}

    async def userinfo(self: StarletteOAuth2App, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("the userinfo endpoint must not be asked")

    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", no_id_token)
    monkeypatch.setattr(StarletteOAuth2App, "userinfo", userinfo)
    response = await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 400
    assert response.json()["detail"] == "login_failed"


async def test_issuer_trailing_slash_keeps_user(app_db: None, monkeypatch: pytest.MonkeyPatch, owner_url: str) -> None:
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "oidc")
    monkeypatch.setenv("BONNETJE_PUBLIC_URL", "https://spend.example")
    monkeypatch.setenv("BONNETJE_OIDC_CLIENT_ID", "bonnetje")
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token({"sub": "slash", "name": "S"}))
    ids = []
    for issuer in (ISSUER, f"{ISSUER}/"):
        monkeypatch.setenv("BONNETJE_OIDC_ISSUER", issuer)
        get_settings.cache_clear()
        app = create_app(get_settings())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://spend.example"
        ) as client:
            await client.get("/auth/callback", params={"code": "c", "state": "s"})
            ids.append((await client.get("/api/me")).json()["id"])
    assert ids[0] == ids[1]
    rows = await owner_fetch(owner_url, "select oidc_issuer from app_user where oidc_subject = 'slash'")
    assert [row["oidc_issuer"] for row in rows] == [ISSUER]


async def test_oidc_callback_error_is_reported(oidc_client: httpx.AsyncClient) -> None:
    response = await oidc_client.get("/auth/callback", params={"error": "access_denied", "state": "s"})
    assert response.status_code == 400
    assert response.json()["detail"] == "login_failed"
    assert SESSION_COOKIE not in response.headers.get("set-cookie", "")


@respx.mock
async def test_oidc_logout_returns_provider_url(
    oidc_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get(f"{ISSUER}/.well-known/openid-configuration").respond(json=METADATA)
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token({"sub": "s5", "name": "N"}))
    await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    response = await oidc_client.post("/auth/logout", headers={"X-Requested-With": "bonnetje"})
    assert response.json() == {"redirect": f"{ISSUER}/end-session"}


async def test_me_lists_households(api_client: httpx.AsyncClient) -> None:
    user_id = UUID((await api_client.get("/api/me")).json()["id"])
    async with user_session(user_id) as session:
        household_id = (
            await session.execute(insert(Household).values(name="Home", created_by=user_id).returning(Household.id))
        ).scalar_one()
        await session.execute(insert(HouseholdMember).values(household_id=household_id, user_id=user_id, role="owner"))
    me = (await api_client.get("/api/me")).json()
    assert me["households"] == [{"id": str(household_id), "name": "Home", "role": "owner"}]


async def test_resolve_scope(app_db: None, make_user: Any) -> None:
    alice: UUID = await make_user("alice")
    bob: UUID = await make_user("bob")
    async with user_session(alice) as session:
        household_id = (
            await session.execute(insert(Household).values(name="Home", created_by=alice).returning(Household.id))
        ).scalar_one()
        await session.execute(insert(HouseholdMember).values(household_id=household_id, user_id=alice, role="owner"))
        assert await resolve_scope("me", alice, session) == [alice]
        assert await resolve_scope(f"household:{household_id}", alice, session) == [alice]

    async with user_session(bob) as session:
        for scope in (f"household:{household_id}", "household:nope", "everyone", ""):
            with pytest.raises(ApiError) as caught:
                await resolve_scope(scope, bob, session)
            assert caught.value.status_code == 404
            assert caught.value.code == "not_found"


async def test_error_shapes(dev_app: FastAPI) -> None:
    @dev_app.get("/api/probe")
    async def probe(n: int) -> dict[str, int]:
        return {"n": n}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://localhost") as client:
        invalid = await client.get("/api/probe", params={"n": "x"})
        assert invalid.status_code == 422
        assert invalid.json()["detail"] == "invalid_request"
        assert "n" in invalid.json()["message"]

        missing = await client.get("/api/nothing-here")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "not_found", "message": "Not Found"}
