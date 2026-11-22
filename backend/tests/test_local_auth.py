"""Local accounts: config, login, throttling, sessions, registration, resets and setup."""

import asyncio
import hashlib
import json
import logging
import re
from base64 import b64encode
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import itsdangerous
import pytest
from argon2 import PasswordHasher
from authlib.integrations.starlette_client import (  # pyrefly: ignore[untyped-import]
    StarletteOAuth2App,
)
from conftest import (
    OIDC_ISSUER,
    PUBLIC_URL,
    ClientFactory,
    LocalUserFactory,
    normal_env,
    unique,
)
from fastapi import FastAPI

from bonnetje import cli, throttle
from bonnetje.api import auth, local_auth
from bonnetje.api.app import LOGIN_COOKIE, create_app
from bonnetje.api.auth import SESSION_COOKIE, SETUP_MARK, make_setup_token, setup_token_matches
from bonnetje.config import get_settings
from bonnetje.db.engine import dispose_engine

PASSWORD = "a quiet orange bicycle"
NEW_PASSWORD = "seven green lanterns glow"


def rule(free: int, base: int, cap: int) -> throttle.Rule:
    return throttle.Rule(
        free=free, base_seconds=base, cap_seconds=cap, forget_after=timedelta(days=1)
    )


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the address delays instead of sleeping through them."""
    recorded: list[float] = []

    async def _sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(throttle, "sleep", _sleep)
    return recorded


async def owner_fetch(dsn: str, sql: str, *args: object) -> list[Any]:
    conn = await asyncpg.connect(dsn.replace("+asyncpg", ""))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def login(client: httpx.AsyncClient, identifier: str, password: str) -> httpx.Response:
    return await client.post(
        "/auth/local/login", json={"identifier": identifier, "password": password}
    )


@pytest.fixture(autouse=True)
async def clear_throttle(owner_url: str) -> None:
    """Start each test without failed logins; all test clients share one address."""
    await owner_fetch(owner_url, "delete from login_throttle")


def fake_token(userinfo: dict[str, Any]) -> Any:
    async def _authorize(self: StarletteOAuth2App, request: Any, **kwargs: Any) -> dict[str, Any]:
        return {"access_token": "at", "userinfo": userinfo}

    return _authorize


async def test_config_lists_both_methods(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    await make_local_user(unique("someone"), PASSWORD)
    client = await make_client()
    response = await client.get("/auth/config")
    assert response.status_code == 200
    assert response.json() == {
        "methods": ["local", "oidc"],
        "registration_open": False,
        "setup_required": False,
        "oidc_name": "idp",
    }


async def test_config_uses_the_configured_provider_name(
    app_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal_env(monkeypatch)
    monkeypatch.setenv("BONNETJE_OIDC_PROVIDER_NAME", "Authentik")
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL
    ) as client:
        assert (await client.get("/auth/config")).json()["oidc_name"] == "Authentik"


async def test_config_has_no_provider_name_without_oidc(
    app_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal_env(monkeypatch, oidc=False)
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL
    ) as client:
        assert (await client.get("/auth/config")).json()["oidc_name"] is None


async def test_config_without_local_or_in_dev_mode(
    app_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal_env(monkeypatch)
    monkeypatch.setenv("BONNETJE_AUTH_LOCAL", "false")
    get_settings.cache_clear()
    oidc_only = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=oidc_only), base_url=PUBLIC_URL
    ) as client:
        assert (await client.get("/auth/config")).json()["methods"] == ["oidc"]
        refused = await client.post(
            "/auth/local/login",
            json={"identifier": "x", "password": PASSWORD},
            headers={"X-Requested-With": "bonnetje"},
        )
        assert refused.status_code == 404

    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    monkeypatch.setenv("BONNETJE_PUBLIC_URL", "http://localhost")
    monkeypatch.setenv("BONNETJE_AUTH_LOCAL", "true")
    get_settings.cache_clear()
    dev = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=dev), base_url="http://localhost"
    ) as client:
        assert (await client.get("/auth/config")).json()["methods"] == ["dev"]


async def test_login_rotates_session(
    make_client: ClientFactory, make_local_user: LocalUserFactory, owner_url: str
) -> None:
    name = unique("anna")
    user = await make_local_user(name, PASSWORD)
    client = await make_client()

    first = await login(client, name, PASSWORD)
    assert first.status_code == 200
    assert first.json() == {"status": "ok"}
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    first_token = client.cookies[SESSION_COOKIE]

    second = await login(client, name.upper(), PASSWORD)
    assert second.status_code == 200
    second_token = client.cookies[SESSION_COOKIE]
    assert second_token != first_token
    assert (
        await owner_fetch(
            owner_url, "select 1 from web_session where token_hash = $1", token_hash(first_token)
        )
        == []
    )

    me = (await client.get("/api/me")).json()
    assert me["id"] == str(user)
    assert me["username"] == name
    assert me["is_admin"] is False
    assert me["has_password"] is True
    assert me["has_oidc"] is False
    rows = await owner_fetch(owner_url, "select last_login_at from app_user where id = $1", user)
    assert rows[0]["last_login_at"] is not None


async def test_login_with_email(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    name = unique("bram")
    await make_local_user(name, PASSWORD, email=f"{name}@Example.com")
    client = await make_client()
    assert (await login(client, f"{name}@example.COM", PASSWORD)).status_code == 200


async def test_failures_are_generic(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    name = unique("cato")
    disabled = unique("dirk")
    await make_local_user(name, PASSWORD)
    await make_local_user(disabled, PASSWORD, disabled=True)
    client = await make_client()
    bodies = []
    for identifier, password in (
        (name, "not the right password"),
        (unique("nobody"), PASSWORD),
        (disabled, PASSWORD),
    ):
        response = await login(client, identifier, password)
        assert response.status_code == 401
        assert SESSION_COOKIE not in response.headers.get("set-cookie", "")
        bodies.append(response.json())
    assert bodies[0] == bodies[1] == bodies[2]
    assert bodies[0]["detail"] == "invalid_credentials"


def test_lock_grows_exponentially() -> None:
    expected = [0, 0, 0, 2, 4, 8, 16, 32, 60]
    assert [rule(3, 2, 60).lock_seconds(n) for n in range(1, 10)] == expected


async def test_account_lockout(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(throttle, "ACCOUNT", rule(2, 60, 600))
    name, other = unique("eva"), unique("fred")
    await make_local_user(name, PASSWORD)
    await make_local_user(other, PASSWORD)
    client = await make_client()

    for _ in range(3):
        assert (await login(client, name, "wrong password!")).status_code == 401
    locked = await login(client, name, PASSWORD)
    assert locked.status_code == 429
    assert locked.json()["detail"] == "too_many_attempts"
    assert 0 < int(locked.headers["retry-after"]) <= 60
    assert (await login(client, other, PASSWORD)).status_code == 200


async def test_success_clears_account_failures(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(throttle, "ACCOUNT", rule(2, 60, 600))
    name = unique("gijs")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    for _ in range(2):
        assert (await login(client, name, "wrong password!")).status_code == 401
    assert (await login(client, name, PASSWORD)).status_code == 200
    for _ in range(2):
        assert (await login(client, name, "wrong password!")).status_code == 401
    assert (await login(client, name, PASSWORD)).status_code == 200


async def test_parallel_logins_cannot_pass_the_lock(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(throttle, "ACCOUNT", rule(2, 60, 600))
    name = unique("burst")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    responses = await asyncio.gather(
        *(login(client, name, f"wrong password {n}!") for n in range(12))
    )
    statuses = sorted(response.status_code for response in responses)
    # The free attempts and the one that sets the lock get their password checked.
    assert statuses == [401] * 3 + [429] * 9
    assert (await login(client, name, PASSWORD)).status_code == 429


async def test_name_variants_share_one_lock(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
    owner_url: str,
) -> None:
    monkeypatch.setattr(throttle, "ACCOUNT", rule(2, 60, 600))
    name = unique("isabel")
    user = await make_local_user(name, PASSWORD, email=f"{name}@example.com")
    client = await make_client()
    for identifier in (name.upper(), f"{name.title()}@Example.COM", f" {name} "):
        assert (await login(client, identifier, "wrong password!")).status_code == 401
    assert (await login(client, name.swapcase(), PASSWORD)).status_code == 429
    keys = {row["key"] for row in await owner_fetch(owner_url, "select key from login_throttle")}
    assert f"account:{user}" in keys
    assert not any(key.startswith("name:") for key in keys)


async def test_dotted_capital_i_is_not_the_plain_name(
    make_client: ClientFactory, make_local_user: LocalUserFactory, owner_url: str
) -> None:
    name = unique("isabel")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    response = await login(client, "İ" + name[1:], PASSWORD)
    assert response.status_code == 401
    keys = {row["key"] for row in await owner_fetch(owner_url, "select key from login_throttle")}
    assert any(key.startswith("name:") for key in keys)
    assert not any(key.startswith("account:") for key in keys)


async def test_unknown_names_lock_like_accounts(
    make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throttle, "ACCOUNT", rule(2, 60, 600))
    client = await make_client()
    nobody = unique("nobody")
    for _ in range(3):
        assert (await login(client, nobody, "wrong password!")).status_code == 401
    locked = await login(client, nobody.upper(), "wrong password!")
    assert locked.status_code == 429
    assert locked.json()["detail"] == "too_many_attempts"


async def test_address_delays_but_never_locks(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
    owner_url: str,
    waits: list[float],
) -> None:
    monkeypatch.setattr(throttle, "ADDRESS", rule(2, 1, 3))
    name = unique("hans")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    for _ in range(4):
        assert (await login(client, unique("guess"), "wrong password!")).status_code == 401
    assert (await login(client, name, PASSWORD)).status_code == 200
    assert waits == [1, 2, 3]
    rows = await owner_fetch(
        owner_url, "select failures, locked_until from login_throttle where key = 'ip:127.0.0.1'"
    )
    assert rows[0]["locked_until"] is None
    assert rows[0]["failures"] == 4


async def test_setup_registration_and_links_are_delayed_per_address(
    make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    monkeypatch.setattr(throttle, "ADDRESS", rule(1, 1, 3))
    client = await make_client()
    for path, body in (
        ("/auth/register", {"username": unique("kees"), "password": PASSWORD}),
        ("/auth/password-reset", {"token": "nope", "password": PASSWORD}),
        ("/auth/token/check", {"token": "nope"}),
        ("/auth/setup", setup_body("nope")),
        ("/auth/setup/oidc", {"token": "nope"}),
    ):
        assert (await client.post(path, json=body)).status_code in (403, 409, 410)
    assert waits == [1, 2, 3, 3]


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("203.0.113.9", "ip:203.0.113.9"),
        ("::ffff:203.0.113.9", "ip:203.0.113.9"),
        ("2001:db8:1:2:3:4:5:6", "ip:2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff::1", "ip:2001:db8:1:2::/64"),
        (None, "ip:unknown"),
    ],
)
def test_address_keys(address: str | None, key: str) -> None:
    assert throttle.address_key(address) == key


async def _address_keys(
    monkeypatch: pytest.MonkeyPatch, owner_url: str, trusted: str, forwarded: list[str]
) -> set[str]:
    """Fail logins from 127.0.0.1 with the given X-Forwarded-For values; return the address
    keys the throttle counted."""
    normal_env(monkeypatch)
    monkeypatch.setenv("BONNETJE_TRUSTED_PROXIES", trusted)
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url=PUBLIC_URL,
        headers={"X-Requested-With": "bonnetje"},
    ) as client:
        for address in forwarded:
            await client.post(
                "/auth/local/login",
                json={"identifier": unique("guess"), "password": "wrong password!"},
                headers={"X-Forwarded-For": address},
            )
    rows = await owner_fetch(owner_url, "select key from login_throttle where key like 'ip:%'")
    return {row["key"] for row in rows}


async def test_forwarded_for_ignored_from_untrusted_peer(
    app_db: None, monkeypatch: pytest.MonkeyPatch, owner_url: str
) -> None:
    keys = await _address_keys(monkeypatch, owner_url, "10.0.0.0/8", ["203.0.113.1", "203.0.113.2"])
    assert keys == {"ip:127.0.0.1"}


async def test_forwarded_for_used_from_trusted_proxy(
    app_db: None, monkeypatch: pytest.MonkeyPatch, owner_url: str
) -> None:
    keys = await _address_keys(
        monkeypatch, owner_url, "192.0.2.7, 127.0.0.0/8", ["203.0.113.1", "203.0.113.2"]
    )
    assert keys == {"ip:203.0.113.1", "ip:203.0.113.2"}


async def test_spoofed_header_counts_under_the_peer(
    app_db: None, monkeypatch: pytest.MonkeyPatch, owner_url: str, waits: list[float]
) -> None:
    monkeypatch.setattr(throttle, "ADDRESS", rule(2, 1, 600))
    await _address_keys(monkeypatch, owner_url, "10.0.0.1", ["198.51.100.1"] * 3)
    rows = await owner_fetch(
        owner_url, "select failures from login_throttle where key = $1", "ip:127.0.0.1"
    )
    assert rows[0]["failures"] == 3
    assert waits == [1]


async def test_login_rehashes_weak_hash(
    make_client: ClientFactory, make_local_user: LocalUserFactory, owner_url: str
) -> None:
    name = unique("ina")
    user = await make_local_user(name, PASSWORD)
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    await owner_fetch(
        owner_url, "update user_credential set password_hash = $2 where user_id = $1", user, weak
    )
    client = await make_client()
    assert (await login(client, name, PASSWORD)).status_code == 200
    rows = await owner_fetch(
        owner_url, "select password_hash from user_credential where user_id = $1", user
    )
    assert rows[0]["password_hash"] != weak
    assert (await login(client, name, PASSWORD)).status_code == 200


async def test_change_password_ends_other_sessions(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    name = unique("jan")
    await make_local_user(name, PASSWORD)
    here, elsewhere = await make_client(), await make_client()
    await login(here, name, PASSWORD)
    await login(elsewhere, name, PASSWORD)
    old_token = here.cookies[SESSION_COOKIE]

    wrong = await here.post(
        "/api/me/password",
        json={"current_password": "not my password", "new_password": NEW_PASSWORD},
    )
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == "wrong_password"
    weak = await here.post(
        "/api/me/password", json={"current_password": PASSWORD, "new_password": "short"}
    )
    assert weak.status_code == 422
    assert weak.json()["detail"] == "password_too_short"

    changed = await here.post(
        "/api/me/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert changed.status_code == 200
    assert here.cookies[SESSION_COOKIE] != old_token
    assert (await here.get("/api/me")).status_code == 200
    assert (await elsewhere.get("/api/me")).status_code == 401

    fresh = await make_client()
    assert (await login(fresh, name, PASSWORD)).status_code == 401
    assert (await login(fresh, name, NEW_PASSWORD)).status_code == 200


async def test_change_password_needs_local_account(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post(
        "/api/me/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "no_password"


async def test_password_change_shares_the_account_lock(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = unique("lock")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    assert (await login(client, name, PASSWORD)).status_code == 200
    monkeypatch.setattr(throttle, "ACCOUNT", rule(1, 60, 600))
    other = await make_client()
    for _ in range(2):
        assert (await login(other, name, "wrong password!")).status_code == 401
    change = await client.post(
        "/api/me/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert change.status_code == 429
    # A typed name cannot reach another account's key.
    other_name = unique("lock")
    other_user = await make_local_user(other_name, PASSWORD)
    for _ in range(2):
        await login(other, f"account:{other_user}", "wrong password!")
    assert (await login(other, other_name, PASSWORD)).status_code == 200


@pytest.fixture
def hashes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the passwords the local-account routes hash."""
    hashed: list[str] = []
    real = local_auth.hash_password_async

    async def _hash(password: str) -> str:
        hashed.append(password)
        return await real(password)

    monkeypatch.setattr(local_auth, "hash_password_async", _hash)
    return hashed


async def test_links_and_registration_are_checked_before_hashing(
    make_client: ClientFactory, hashes: list[str]
) -> None:
    client = await make_client()
    for path, body, status in (
        ("/auth/register", {"username": unique("kees"), "password": PASSWORD}, 403),
        (
            "/auth/register",
            {"invite": "nope", "username": unique("kees"), "password": PASSWORD},
            410,
        ),
        ("/auth/password-reset", {"token": "nope", "password": PASSWORD}, 410),
        ("/auth/setup", setup_body("nope"), 409),
    ):
        assert (await client.post(path, json=body)).status_code == status
    assert hashes == []


async def test_reset_refuses_the_users_own_name(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    admin = await admin_client(make_client, make_local_user)
    name = unique("ricardo-ricardo")
    user = await make_local_user(name, PASSWORD)
    token = (await admin.post(f"/api/admin/users/{user}/password-reset")).json()["url"]
    token = token.rsplit("/", 1)[1]
    guest = await make_client()
    response = await guest.post("/auth/password-reset", json={"token": token, "password": name})
    assert response.status_code == 422
    assert response.json()["detail"] == "password_matches_name"
    assert (await guest.post("/auth/token/check", json={"token": token})).status_code == 200


async def test_responses_send_no_referrer_to_other_sites(make_client: ClientFactory) -> None:
    client = await make_client()
    for response in (await client.get("/auth/config"), await client.post("/auth/logout")):
        assert response.headers["referrer-policy"] == "same-origin"


async def test_registration_closed_by_default(make_client: ClientFactory) -> None:
    client = await make_client()
    response = await client.post(
        "/auth/register", json={"username": unique("kees"), "password": PASSWORD}
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "registration_closed"


async def test_open_registration(make_client: ClientFactory, owner_url: str) -> None:
    await owner_fetch(owner_url, "update instance_setting set registration_open = true")
    try:
        client = await make_client()
        assert (await client.get("/auth/config")).json()["registration_open"] is True
        name = unique("lies-lies-lies")
        weak = await client.post("/auth/register", json={"username": name, "password": name})
        assert weak.status_code == 422
        assert weak.json()["detail"] == "password_matches_name"
        response = await client.post(
            "/auth/register",
            json={
                "username": unique("lies"),
                "email": f"{name}@example.com",
                "display_name": "Lies",
                "password": PASSWORD,
            },
        )
        assert response.status_code == 201
        me = (await client.get("/api/me")).json()
        assert me["display_name"] == "Lies"
        assert me["is_admin"] is False
        taken = await (await make_client()).post(
            "/auth/register", json={"username": me["username"].upper(), "password": PASSWORD}
        )
        assert taken.status_code == 409
        assert taken.json()["detail"] == "name_taken"
    finally:
        await owner_fetch(owner_url, "update instance_setting set registration_open = false")


@pytest.mark.parametrize("username", ["has@sign", "", "with space", "x" * 65])
async def test_username_shape(make_client: ClientFactory, username: str) -> None:
    client = await make_client()
    response = await client.post(
        "/auth/register", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 422


async def admin_client(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> httpx.AsyncClient:
    name = unique("admin")
    await make_local_user(name, PASSWORD, admin=True)
    client = await make_client()
    assert (await login(client, name, PASSWORD)).status_code == 200
    return client


async def test_invite_single_use_and_expiry(
    make_client: ClientFactory, make_local_user: LocalUserFactory, owner_url: str
) -> None:
    admin = await admin_client(make_client, make_local_user)
    invite = await admin.post("/api/admin/invites", json={"days": 2})
    assert invite.status_code == 201
    url = invite.json()["url"]
    assert url.startswith(f"{PUBLIC_URL}/register/")
    token = url.rsplit("/", 1)[1]

    guest = await make_client()
    check = await guest.post("/auth/token/check", json={"token": token})
    assert check.status_code == 200
    assert check.json()["kind"] == "invite"

    first = await guest.post(
        "/auth/register", json={"invite": token, "username": unique("max"), "password": PASSWORD}
    )
    assert first.status_code == 201
    again = await (await make_client()).post(
        "/auth/register", json={"invite": token, "username": unique("max"), "password": PASSWORD}
    )
    assert again.status_code == 410
    assert again.json()["detail"] == "token_invalid"
    used = await guest.post("/auth/token/check", json={"token": token})
    assert used.status_code == 410

    expired_token = (
        (await admin.post("/api/admin/invites", json={})).json()["url"].rsplit("/", 1)[1]
    )
    await owner_fetch(
        owner_url,
        "update auth_token set expires_at = now() - interval '1 second' where token_hash = $1",
        token_hash(expired_token),
    )
    late = await (await make_client()).post(
        "/auth/register",
        json={"invite": expired_token, "username": unique("nel"), "password": PASSWORD},
    )
    assert late.status_code == 410


async def test_failed_registration_keeps_invite(
    make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    admin = await admin_client(make_client, make_local_user)
    token = (await admin.post("/api/admin/invites", json={})).json()["url"].rsplit("/", 1)[1]
    taken = (await admin.get("/api/me")).json()["username"]
    guest = await make_client()
    clash = await guest.post(
        "/auth/register", json={"invite": token, "username": taken, "password": PASSWORD}
    )
    assert clash.status_code == 409
    assert (await guest.post("/auth/token/check", json={"token": token})).status_code == 200


async def test_reset_link(make_client: ClientFactory, make_local_user: LocalUserFactory) -> None:
    admin = await admin_client(make_client, make_local_user)
    name = unique("olga")
    user = await make_local_user(name, PASSWORD)
    elsewhere = await make_client()
    await login(elsewhere, name, PASSWORD)

    reset = await admin.post(f"/api/admin/users/{user}/password-reset")
    assert reset.status_code == 201
    url = reset.json()["url"]
    assert url.startswith(f"{PUBLIC_URL}/reset-password/")
    token = url.rsplit("/", 1)[1]

    guest = await make_client()
    assert (await guest.post("/auth/token/check", json={"token": token})).json()["kind"] == "reset"
    weak = await guest.post("/auth/password-reset", json={"token": token, "password": "short"})
    assert weak.status_code == 422
    done = await guest.post("/auth/password-reset", json={"token": token, "password": NEW_PASSWORD})
    assert done.status_code == 200
    assert (await guest.get("/api/me")).json()["id"] == str(user)
    assert (await elsewhere.get("/api/me")).status_code == 401
    again = await guest.post(
        "/auth/password-reset", json={"token": token, "password": NEW_PASSWORD}
    )
    assert again.status_code == 410
    assert (await login(await make_client(), name, NEW_PASSWORD)).status_code == 200


NEW_POSTS = [
    ("/auth/local/login", {"identifier": "x", "password": PASSWORD}),
    ("/auth/setup", {"token": "x", "username": "x", "password": PASSWORD}),
    ("/auth/setup/oidc", {"token": "x"}),
    ("/auth/register", {"username": "x", "password": PASSWORD}),
    ("/auth/token/check", {"token": "x"}),
    ("/auth/password-reset", {"token": "x", "password": PASSWORD}),
    ("/api/me/password", {"current_password": PASSWORD, "new_password": NEW_PASSWORD}),
    ("/api/admin/invites", {}),
    ("/api/admin/users", {"username": "x"}),
    ("/api/admin/users/00000000-0000-0000-0000-000000000000/password-reset", {}),
    ("/api/admin/users/00000000-0000-0000-0000-000000000000/link-oidc", {}),
]


@pytest.mark.parametrize(("path", "body"), NEW_POSTS, ids=[path for path, _ in NEW_POSTS])
async def test_csrf_on_new_posts(
    make_client: ClientFactory, make_local_user: LocalUserFactory, path: str, body: dict
) -> None:
    client = await admin_client(make_client, make_local_user)
    del client.headers["X-Requested-With"]
    response = await client.post(path, json=body)
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/api/admin/settings"),
        ("PATCH", "/api/admin/users/00000000-0000-0000-0000-000000000000"),
        ("DELETE", "/api/admin/users/00000000-0000-0000-0000-000000000000"),
    ],
)
async def test_csrf_on_admin_changes(
    make_client: ClientFactory, make_local_user: LocalUserFactory, method: str, path: str
) -> None:
    client = await admin_client(make_client, make_local_user)
    del client.headers["X-Requested-With"]
    response = await client.request(method, path, json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf"


async def test_oidc_and_local_coexist(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
    owner_url: str,
) -> None:
    name = unique("piet")
    local_user = await make_local_user(name, PASSWORD, email=f"{name}@example.com")
    monkeypatch.setattr(
        StarletteOAuth2App,
        "authorize_access_token",
        fake_token({"sub": unique("sub"), "email": f"{name}@Example.com", "name": "P"}),
    )
    oidc_client = await make_client()
    callback = await oidc_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert callback.status_code == 302
    oidc_me = (await oidc_client.get("/api/me")).json()
    assert oidc_me["has_oidc"] is True
    assert oidc_me["has_password"] is False
    rows = await owner_fetch(
        owner_url,
        "select email_normalized, email_verified from app_user where id = $1",
        oidc_me["id"],
    )
    # The OIDC login is never linked to the local account on its own.
    assert tuple(rows[0]) == (f"{name}@example.com", False)

    local_client = await make_client()
    assert (await login(local_client, name, PASSWORD)).status_code == 200
    local_me = (await local_client.get("/api/me")).json()
    assert local_me["id"] == str(local_user)
    assert oidc_me["id"] != local_me["id"]


@pytest.mark.parametrize(("claim", "verified"), [(True, True), ("true", True), (False, False)])
async def test_oidc_email_verified_is_stored(
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    owner_url: str,
    claim: object,
    verified: bool,
) -> None:
    email = f"{unique('vera')}@example.com"
    monkeypatch.setattr(
        StarletteOAuth2App,
        "authorize_access_token",
        fake_token({"sub": unique("sub"), "email": email, "email_verified": claim}),
    )
    client = await make_client()
    assert (
        await client.get("/auth/callback", params={"code": "c", "state": "s"})
    ).status_code == 302
    rows = await owner_fetch(
        owner_url, "select email_verified from app_user where email = $1", email
    )
    assert rows[0]["email_verified"] is verified


async def test_login_cookie_replaced_by_oidc_login_too(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
    owner_url: str,
) -> None:
    name = unique("quin")
    await make_local_user(name, PASSWORD)
    client = await make_client()
    await login(client, name, PASSWORD)
    old = client.cookies[SESSION_COOKIE]
    monkeypatch.setattr(
        StarletteOAuth2App, "authorize_access_token", fake_token({"sub": unique("s")})
    )
    await client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert (
        await owner_fetch(
            owner_url, "select 1 from web_session where token_hash = $1", token_hash(old)
        )
        == []
    )


async def test_disabled_oidc_user_refused(
    make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, owner_url: str
) -> None:
    subject = unique("sub")
    await owner_fetch(
        owner_url,
        "insert into app_user (oidc_issuer, oidc_subject, disabled_at) values ($1, $2, now())",
        OIDC_ISSUER,
        subject,
    )
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token({"sub": subject}))
    client = await make_client()
    response = await client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 403
    assert response.json()["detail"] == "account_disabled"
    assert SESSION_COOKIE not in response.headers.get("set-cookie", "")


# ---- setup of the first admin, on a database without users ----


@pytest.fixture
async def empty_app(empty_db: str, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    normal_env(monkeypatch)
    return create_app(get_settings())


@pytest.fixture
async def empty_client(empty_app: FastAPI) -> Any:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=empty_app),
        base_url=PUBLIC_URL,
        headers={"X-Requested-With": "bonnetje"},
    ) as client:
        yield client


def setup_body(token: str, username: str = "root") -> dict[str, str]:
    return {"token": token, "username": username, "password": PASSWORD}


async def stored_setup_hash(dsn: str) -> str | None:
    return (await owner_fetch(dsn, "select setup_token_hash from instance_setting"))[0][0]


async def test_setup_creates_first_admin_once(
    empty_client: httpx.AsyncClient, empty_db: str
) -> None:
    assert (await empty_client.get("/auth/config")).json()["setup_required"] is True
    token = await make_setup_token(replace=False)
    assert token is not None and len(token) >= 32
    assert await stored_setup_hash(empty_db) == token_hash(token)

    wrong = await empty_client.post("/auth/setup", json=setup_body("not-the-token"))
    assert wrong.status_code == 403
    assert wrong.json()["detail"] == "setup_token_invalid"

    created = await empty_client.post("/auth/setup", json=setup_body(token))
    assert created.status_code == 201
    me = (await empty_client.get("/api/me")).json()
    assert me["is_admin"] is True
    assert me["username"] == "root"
    assert (await empty_client.get("/auth/config")).json()["setup_required"] is False
    assert await stored_setup_hash(empty_db) is None

    again = await empty_client.post("/auth/setup", json=setup_body(token, "second"))
    assert again.status_code == 409
    assert again.json()["detail"] == "setup_done"


async def test_setup_token_does_not_come_from_the_session_secret(
    empty_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal_env(monkeypatch)
    first = await make_setup_token(replace=False)
    assert first is not None
    assert await make_setup_token(replace=False) is None
    second = await make_setup_token(replace=True)
    assert second is not None and second != first
    settings = get_settings()
    assert not await setup_token_matches(settings, first)
    assert await setup_token_matches(settings, second)


async def test_setup_token_from_settings(empty_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    normal_env(monkeypatch)
    chosen = "my-chosen-setup-token-0123456789"
    monkeypatch.setenv("BONNETJE_SETUP_TOKEN", chosen)
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=PUBLIC_URL,
        headers={"X-Requested-With": "bonnetje"},
    ) as client:
        assert (await client.post("/auth/setup", json=setup_body(chosen))).status_code == 201


def forged_login_cookie(session: dict[str, Any]) -> str:
    """Sign a login cookie the way Starlette does, as anyone knowing the secret could."""
    signer = itsdangerous.TimestampSigner(get_settings().session_secret)
    return signer.sign(b64encode(json.dumps(session).encode())).decode()


async def test_oidc_login_needs_setup_token_on_empty_instance(
    empty_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, empty_db: str
) -> None:
    monkeypatch.setattr(
        StarletteOAuth2App,
        "authorize_access_token",
        fake_token({"sub": "first", "name": "F", "email": "f@example.com", "email_verified": True}),
    )
    refused = await empty_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "setup_required"
    assert await owner_fetch(empty_db, "select 1 from app_user") == []

    token = await make_setup_token(replace=False)
    assert token is not None
    for forged in ({SETUP_MARK: True}, {SETUP_MARK: token_hash("a guess")}):
        empty_client.cookies.set(LOGIN_COOKIE, forged_login_cookie(forged))
        response = await empty_client.get("/auth/callback", params={"code": "c", "state": "s"})
        assert response.status_code == 403
        assert response.json()["detail"] == "setup_required"
    empty_client.cookies.delete(LOGIN_COOKIE)

    wrong = await empty_client.post("/auth/setup/oidc", json={"token": "nope"})
    assert wrong.status_code == 403
    started = await empty_client.post("/auth/setup/oidc", json={"token": token})
    assert started.status_code == 200
    assert started.json() == {"redirect": "/auth/login"}
    done = await empty_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert done.status_code == 302
    me = (await empty_client.get("/api/me")).json()
    assert me["is_admin"] is True
    assert me["has_oidc"] is True
    assert await stored_setup_hash(empty_db) is None
    rows = await owner_fetch(empty_db, "select email_verified from app_user")
    assert rows[0]["email_verified"] is True


async def test_oidc_setup_mark_stops_working_with_a_new_token(
    empty_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token({"sub": "f"}))
    token = await make_setup_token(replace=False)
    assert token is not None
    assert (await empty_client.post("/auth/setup/oidc", json={"token": token})).status_code == 200
    await make_setup_token(replace=True)
    response = await empty_client.get("/auth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 403
    assert response.json()["detail"] == "setup_required"


async def test_dev_login_on_empty_instance_is_admin(
    empty_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    get_settings.cache_clear()
    app = create_app(get_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        assert (await client.get("/auth/config")).json()["setup_required"] is False
        await client.get("/auth/login")
        assert (await client.get("/api/me")).json()["is_admin"] is True


async def test_setup_token_logged_once_while_empty(
    empty_db: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    normal_env(monkeypatch)
    settings = get_settings()
    caplog.set_level(logging.WARNING, logger="bonnetje.api")
    await auth.log_setup_token(settings)
    assert f"{PUBLIC_URL}/setup" in caplog.text
    found = re.search(r"setup token (\S+) \(shown only this once\)", caplog.text)
    assert found is not None
    token = found.group(1)
    assert await setup_token_matches(settings, token)

    caplog.clear()
    await auth.log_setup_token(settings)
    assert token not in caplog.text
    assert "python -m bonnetje.cli setup-token" in caplog.text
    assert await setup_token_matches(settings, token)


async def test_cli_makes_a_new_setup_token(
    empty_db: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    normal_env(monkeypatch)
    old = await make_setup_token(replace=False)
    assert old is not None
    await dispose_engine()
    assert await asyncio.to_thread(cli.main, ["setup-token"]) == 0
    new = capsys.readouterr().out.strip()
    assert new and new != old
    settings = get_settings()
    assert await setup_token_matches(settings, new)
    assert not await setup_token_matches(settings, old)


async def test_setup_token_not_logged_once_set_up(
    app_db: None,
    make_local_user: LocalUserFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await make_local_user(unique("someone"), PASSWORD)
    normal_env(monkeypatch)
    caplog.set_level(logging.WARNING, logger="bonnetje.api")
    await auth.log_setup_token(get_settings())
    assert caplog.text == ""
    assert await make_setup_token(replace=True) is None
