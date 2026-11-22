"""The admin API: who may use it, what it shows, and what it changes."""

from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory, LocalUserFactory, unique

from bonnetje.login_names import normalize_name

PASSWORD = "a quiet orange bicycle"
NOBODY = "00000000-0000-0000-0000-000000000000"
# Fields that would show what someone buys or spends; no admin response may have them.
FINANCIAL = {
    "total_cents",
    "amount_cents",
    "receipts",
    "lines",
    "spend",
    "store",
    "name_of_product",
}


async def owner_fetch(dsn: str, sql: str, *args: object) -> list[Any]:
    conn = await asyncpg.connect(dsn.replace("+asyncpg", ""))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def logged_in(
    make_client: ClientFactory, make_local_user: LocalUserFactory, *, admin: bool
) -> tuple[httpx.AsyncClient, UUID, str]:
    name = unique("admin" if admin else "user")
    user = await make_local_user(name, PASSWORD, admin=admin, email=f"{name}@example.com")
    client = await make_client()
    response = await client.post(
        "/auth/local/login", json={"identifier": name, "password": PASSWORD}
    )
    assert response.status_code == 200
    return client, user, name


@pytest.fixture
async def admin(make_client: ClientFactory, make_local_user: LocalUserFactory) -> httpx.AsyncClient:
    return (await logged_in(make_client, make_local_user, admin=True))[0]


ADMIN_CALLS = [
    ("GET", "/api/admin/users", None),
    ("POST", "/api/admin/users", {"username": "newbie"}),
    ("PATCH", f"/api/admin/users/{NOBODY}", {"disabled": True}),
    ("DELETE", f"/api/admin/users/{NOBODY}?confirm=x", None),
    ("POST", f"/api/admin/users/{NOBODY}/password-reset", None),
    (
        "POST",
        f"/api/admin/users/{NOBODY}/link-oidc",
        {"oidc_user_id": NOBODY, "confirm_username": "x", "confirm_email": "x@example.com"},
    ),
    ("POST", "/api/admin/invites", {}),
    ("GET", "/api/admin/settings", None),
    ("PATCH", "/api/admin/settings", {"registration_open": True}),
    ("GET", "/api/admin/app-settings", None),
    ("PATCH", "/api/admin/app-settings", {"sync_hour": 8}),
    ("GET", "/api/admin/health", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_CALLS)
async def test_non_admin_gets_403(
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    client, _, _ = await logged_in(make_client, make_local_user, admin=False)
    response = await client.request(method, path, json=body)
    assert response.status_code == 403
    assert response.json()["detail"] == "admin_required"


async def test_disabled_admin_is_refused(
    make_client: ClientFactory, make_local_user: LocalUserFactory, owner_url: str
) -> None:
    client, user, _ = await logged_in(make_client, make_local_user, admin=True)
    await owner_fetch(owner_url, "update app_user set disabled_at = now() where id = $1", user)
    assert (await client.get("/api/admin/users")).status_code == 403


async def test_dev_users_are_not_admins(api_client: httpx.AsyncClient) -> None:
    assert (await api_client.get("/api/admin/users")).status_code == 403


async def test_logged_out_gets_401(make_client: ClientFactory) -> None:
    client = await make_client()
    assert (await client.get("/api/admin/users")).status_code == 401


# The response lists every user in the shared database, so a short number could turn up by
# chance in an id or a timestamp. This one is too long for that.
SECRET_TOTAL = 987654321


async def test_list_users_shows_metadata_only(
    admin: httpx.AsyncClient,
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    _, user, name = await logged_in(make_client, make_local_user, admin=False)
    await owner_fetch(
        owner_url,
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'r', now(), $2)",
        user,
        SECRET_TOTAL,
    )
    await owner_fetch(
        owner_url,
        "insert into sync_job (user_id, state, error, finished_at)"
        " values ($1, 'failed', 'AH said no', now())",
        user,
    )
    response = await admin.get("/api/admin/users")
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    row = rows[str(user)]
    assert row["name"] == name
    assert row["username"] == name
    assert row["email"] == f"{name}@example.com"
    assert row["auth_methods"] == ["local"]
    assert row["is_admin"] is False
    assert row["disabled"] is False
    assert row["last_login_at"] is not None
    assert row["ah_status"] is None
    assert row["last_job_state"] == "failed"
    assert row["last_job_error"] == "AH said no"
    assert not FINANCIAL & set(row)
    assert str(SECRET_TOTAL) not in response.text


async def test_admin_cannot_read_receipts_through_the_api(
    admin: httpx.AsyncClient,
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    _, user, _ = await logged_in(make_client, make_local_user, admin=False)
    await owner_fetch(
        owner_url,
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'secret', now(), 777)",
        user,
    )
    days = {"from": "2000-01-01", "to": "2100-01-01"}
    receipts = await admin.get("/api/receipts", params={"scope": "me", **days})
    assert receipts.status_code == 200
    assert "secret" not in receipts.text
    assert "777" not in receipts.text
    others = await admin.get("/api/receipts", params={"scope": f"household:{user}", **days})
    assert others.status_code == 404


async def test_create_user_with_password_link(
    admin: httpx.AsyncClient, make_client: ClientFactory, owner_url: str
) -> None:
    name = unique("new")
    response = await admin.post(
        "/api/admin/users",
        json={"username": name, "email": f"{name}@Example.com", "display_name": "New One"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["username"] == name
    assert body["user"]["name"] == "New One"
    assert body["user"]["auth_methods"] == []
    rows = await owner_fetch(
        owner_url,
        "select email_normalized, email_verified from app_user where id = $1",
        UUID(body["user"]["id"]),
    )
    # An email the admin entered counts as verified.
    assert tuple(rows[0]) == (f"{name}@example.com", True)
    token = body["password_link"]["url"].rsplit("/", 1)[1]

    taken = await admin.post("/api/admin/users", json={"username": name.upper()})
    assert taken.status_code == 409
    assert taken.json()["detail"] == "name_taken"

    newcomer = await make_client()
    done = await newcomer.post("/auth/password-reset", json={"token": token, "password": PASSWORD})
    assert done.status_code == 200
    me = (await newcomer.get("/api/me")).json()
    assert me["username"] == name
    assert me["has_password"] is True


async def test_disable_and_enable(
    admin: httpx.AsyncClient, make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    client, user, name = await logged_in(make_client, make_local_user, admin=False)
    disabled = await admin.patch(f"/api/admin/users/{user}", json={"disabled": True})
    assert disabled.status_code == 200
    assert disabled.json()["disabled"] is True
    assert (await client.get("/api/me")).status_code == 401
    login = {"identifier": name, "password": PASSWORD}
    assert (await client.post("/auth/local/login", json=login)).status_code == 401

    enabled = await admin.patch(f"/api/admin/users/{user}", json={"disabled": False})
    assert enabled.json()["disabled"] is False
    assert (await client.post("/auth/local/login", json=login)).status_code == 200


async def test_make_admin(
    admin: httpx.AsyncClient, make_client: ClientFactory, make_local_user: LocalUserFactory
) -> None:
    client, user, _ = await logged_in(make_client, make_local_user, admin=False)
    assert (await client.get("/api/admin/users")).status_code == 403
    promoted = await admin.patch(f"/api/admin/users/{user}", json={"is_admin": True})
    assert promoted.json()["is_admin"] is True
    assert (await client.get("/api/admin/users")).status_code == 200


async def test_admin_cannot_change_or_delete_self(admin: httpx.AsyncClient) -> None:
    me = (await admin.get("/api/me")).json()
    patch = await admin.patch(f"/api/admin/users/{me['id']}", json={"disabled": True})
    assert patch.status_code == 409
    assert patch.json()["detail"] == "cannot_change_self"
    delete = await admin.delete(
        f"/api/admin/users/{me['id']}", params={"confirm": me["display_name"]}
    )
    assert delete.status_code == 409


async def test_unknown_user_is_404(admin: httpx.AsyncClient) -> None:
    assert (
        await admin.patch(f"/api/admin/users/{NOBODY}", json={"disabled": True})
    ).status_code == 404
    assert (await admin.post(f"/api/admin/users/{NOBODY}/password-reset")).status_code == 404
    assert (
        await admin.delete(f"/api/admin/users/{NOBODY}", params={"confirm": "x"})
    ).status_code == 404


async def test_delete_needs_confirmation(
    admin: httpx.AsyncClient,
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    client, user, name = await logged_in(make_client, make_local_user, admin=False)
    await owner_fetch(
        owner_url,
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'r', now(), 1)",
        user,
    )
    wrong = await admin.delete(f"/api/admin/users/{user}", params={"confirm": "someone else"})
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == "confirm_mismatch"
    assert await owner_fetch(owner_url, "select 1 from app_user where id = $1", user)

    deleted = await admin.delete(f"/api/admin/users/{user}", params={"confirm": name})
    assert deleted.status_code == 204
    assert await owner_fetch(owner_url, "select 1 from app_user where id = $1", user) == []
    assert await owner_fetch(owner_url, "select 1 from receipt where user_id = $1", user) == []
    assert (await client.get("/api/me")).status_code == 401


async def test_reset_needs_local_account(admin: httpx.AsyncClient, make_user: Any) -> None:
    oidc_user = await make_user("oidc")
    response = await admin.post(f"/api/admin/users/{oidc_user}/password-reset")
    assert response.status_code == 409
    assert response.json()["detail"] == "not_local"


async def test_invite_days(admin: httpx.AsyncClient) -> None:
    assert (await admin.post("/api/admin/invites", json={"days": 0})).status_code == 422
    assert (await admin.post("/api/admin/invites", json={"days": 31})).status_code == 422
    assert (await admin.post("/api/admin/invites", json={"days": 30})).status_code == 201


async def test_registration_setting(admin: httpx.AsyncClient, make_client: ClientFactory) -> None:
    assert (await admin.get("/api/admin/settings")).json() == {"registration_open": False}
    try:
        opened = await admin.patch("/api/admin/settings", json={"registration_open": True})
        assert opened.json() == {"registration_open": True}
        guest = await make_client()
        assert (await guest.get("/auth/config")).json()["registration_open"] is True
        registered = await guest.post(
            "/auth/register", json={"username": unique("open"), "password": PASSWORD}
        )
        assert registered.status_code == 201
    finally:
        closed = await admin.patch("/api/admin/settings", json={"registration_open": False})
        assert closed.json() == {"registration_open": False}


async def test_health(admin: httpx.AsyncClient, make_user: Any, owner_url: str) -> None:
    user = await make_user("synced")
    fmt = unique("receipt.gql.")
    for error in ("first error", "latest error"):
        await owner_fetch(
            owner_url,
            "insert into ah_unparsed (user_id, kind, ah_id, ah_format, error)"
            " values ($1, 'receipt', 'x', $2, $3)",
            user,
            fmt,
            error,
        )
    await owner_fetch(
        owner_url,
        "insert into ah_unparsed (user_id, kind, ah_id, ah_format, error, resolved_at)"
        " values ($1, 'receipt', 'y', $2, 'fixed', now())",
        user,
        fmt,
    )
    await owner_fetch(
        owner_url,
        "insert into sync_job (user_id, state, error, finished_at)"
        " values ($1, 'failed', 'token expired', now())",
        user,
    )
    response = await admin.get("/api/admin/health")
    assert response.status_code == 200
    body = response.json()
    row = next(row for row in body["formats"] if row["ah_format"] == fmt)
    assert row["kind"] == "receipt"
    assert row["open"] == 2
    assert row["last_error"] == "latest error"
    assert body["sync"]["failed_last_week"] >= 1
    assert {"user_id": str(user), "error": "token expired"}.items() <= next(
        error for error in body["sync"]["recent_errors"] if error["user_id"] == str(user)
    ).items()


async def oidc_user(owner_url: str, email: str, *, verified: bool) -> UUID:
    rows = await owner_fetch(
        owner_url,
        "insert into app_user (oidc_issuer, oidc_subject, email, email_normalized,"
        " email_verified) values ('idp', $1, $2, $3, $4) returning id",
        unique("sub"),
        email,
        normalize_name(email),
        verified,
    )
    return rows[0]["id"]


async def test_link_oidc_account(
    admin: httpx.AsyncClient,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    name = unique("link")
    email = f"{name}@example.com"
    local = await make_local_user(name, PASSWORD, email=email)
    oidc = await oidc_user(owner_url, email, verified=True)
    unverified = await oidc_user(owner_url, email, verified=False)
    stranger = await oidc_user(owner_url, "other@example.com", verified=True)

    def link(target: UUID, other: UUID, username: str = name, typed: str = email) -> Any:
        return admin.post(
            f"/api/admin/users/{target}/link-oidc",
            json={"oidc_user_id": str(other), "confirm_username": username, "confirm_email": typed},
        )

    missing = await admin.post(
        f"/api/admin/users/{local}/link-oidc", json={"oidc_user_id": str(oidc)}
    )
    assert missing.status_code == 422
    for response, code in (
        (await link(local, stranger, typed="other@example.com"), "email_mismatch"),
        (await link(local, unverified), "email_unverified"),
        (await link(oidc, local), "not_local"),
    ):
        assert response.status_code == 409
        assert response.json()["detail"] == code
    for username, typed in ((name, "other@example.com"), ("someone", email)):
        wrong = await link(local, oidc, username, typed)
        assert wrong.status_code == 400
        assert wrong.json()["detail"] == "confirm_mismatch"
    assert await owner_fetch(owner_url, "select 1 from app_user where id = $1", oidc)

    linked = await link(local, oidc, name.upper(), email.upper())
    assert linked.status_code == 200
    assert linked.json()["auth_methods"] == ["local", "oidc"]
    assert await owner_fetch(owner_url, "select 1 from app_user where id = $1", oidc) == []
