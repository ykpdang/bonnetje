"""Accounts in the database: what the app role can reach, and the admin functions."""

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from bonnetje.config import get_settings
from bonnetje.db.engine import _sessionmaker, system_session, user_session
from bonnetje.login_names import normalize_name, normalize_optional

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]

ADMIN_USER_COLUMNS = {
    "id",
    "name",
    "username",
    "email",
    "created_at",
    "last_login_at",
    "is_admin",
    "disabled",
    "has_password",
    "has_oidc",
    "ah_status",
    "ah_last_sync_at",
    "ah_last_sync_error",
    "job_state",
    "job_error",
    "job_at",
}


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture
def owner(owner_url: str) -> Owner:
    dsn = owner_url.replace("+asyncpg", "")

    async def _run(sql: str, *args: object) -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return _run


@pytest.fixture
def make_admin(make_user: MakeUser, owner: Owner) -> MakeUser:
    async def _make(name: str) -> UUID:
        user = await make_user(name)
        await owner("update app_user set is_admin = true where id = $1", user)
        return user

    return _make


async def _local_user(owner: Owner, name: str, email: str | None = None) -> UUID:
    username = f"{name}-{secrets.token_hex(4)}"
    rows = await owner(
        "insert into app_user (username, username_normalized, email, email_normalized,"
        " display_name) values ($1, $2, $3, $4, $1) returning id",
        username,
        normalize_name(username),
        email,
        normalize_optional(email),
    )
    await owner(
        "insert into user_credential (user_id, password_hash) values ($1, 'x')", rows[0]["id"]
    )
    return rows[0]["id"]


@pytest.mark.parametrize("table", ["user_credential", "auth_token"])
async def test_app_role_cannot_touch_secret_tables(
    table: str, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("a")
    await owner("update app_user set is_admin = true where id = $1", user)
    for opener in (system_session, lambda: user_session(user)):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with opener() as session:
                await session.execute(text(f"select * from {table}"))


async def test_app_role_reads_but_cannot_change_settings(clear_app_settings: None) -> None:
    async with system_session() as session:
        assert (
            await session.execute(text("select registration_open from instance_setting"))
        ).scalar_one() is False
        saved = (
            await session.execute(text("select sync_hour, auth_local from instance_setting"))
        ).one()
        assert tuple(saved) == (None, None)
    for sql in (
        "update instance_setting set registration_open = true",
        "update instance_setting set sync_hour = 1",
        "select setup_token_hash from instance_setting",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with system_session() as session:
                await session.execute(text(sql))


@pytest.mark.parametrize("assignment", ["sync_hour = 24", "catalogue_requests_per_day = 0"])
async def test_saved_values_are_range_checked(assignment: str, owner: Owner) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await owner(f"update instance_setting set {assignment}")


@pytest.mark.parametrize(
    "call",
    [
        "select * from bonnetje_admin_users()",
        "select bonnetje_admin_set_registration(true)",
        "select * from bonnetje_admin_format_health()",
        "select * from bonnetje_admin_sync_health()",
        "select * from bonnetje_admin_sync_errors(5)",
        "select bonnetje_admin_create_user('x', 'x', null, null, null, true)",
        "select bonnetje_admin_set_app_settings("
        "null, null, null, null, null, null, null, null, null, null, null)",
    ],
)
async def test_admin_functions_refuse_non_admins(
    call: str, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("plain")
    disabled_admin = await make_user("disabled-admin")
    await owner(
        "update app_user set is_admin = true, disabled_at = now() where id = $1", disabled_admin
    )
    for opener in (
        system_session,
        lambda: user_session(user),
        lambda: user_session(disabled_admin),
    ):
        with pytest.raises(DBAPIError, match="admin_required"):
            async with opener() as session:
                await session.execute(text(call))


async def test_admin_list_has_metadata_only(make_admin: MakeUser, make_user: MakeUser) -> None:
    admin = await make_admin("admin")
    other = await make_user("other")
    async with user_session(admin) as session:
        result = await session.execute(text("select * from bonnetje_admin_users()"))
        rows = {row.id: row for row in result}
    assert set(result.keys()) == ADMIN_USER_COLUMNS
    assert rows[other].has_oidc is True
    assert rows[other].has_password is False
    assert rows[admin].is_admin is True


async def test_admin_cannot_read_other_users_receipts(
    make_admin: MakeUser, make_user: MakeUser, owner: Owner
) -> None:
    admin = await make_admin("admin")
    other = await make_user("other")
    await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'r', now(), 999)",
        other,
    )
    async with user_session(admin) as session:
        for table in ("receipt", "receipt_line", "ah_account", "ah_unparsed", "budget"):
            count = await session.execute(
                text(f"select count(*) from {table} where user_id = :u"), {"u": other}
            )
            assert count.scalar_one() == 0


async def test_disable_ends_sessions_and_blocks_login(
    make_admin: MakeUser, make_user: MakeUser, owner: Owner
) -> None:
    admin = await make_admin("admin")
    user = await make_user("user")
    await owner(
        "insert into web_session (token_hash, user_id, expires_at)"
        " values ($1, $2, now() + interval '1 day')",
        secrets.token_hex(8),
        user,
    )
    async with user_session(admin) as session:
        await session.execute(
            text("select bonnetje_admin_update_user(:u, true, null)"), {"u": user}
        )
    assert await owner("select 1 from web_session where user_id = $1", user) == []
    async with system_session() as session:
        allowed = await session.execute(text("select bonnetje_mark_login(:u)"), {"u": user})
        assert allowed.scalar_one() is False


async def test_admin_cannot_change_self(make_admin: MakeUser) -> None:
    admin = await make_admin("admin")
    for call in (
        "select bonnetje_admin_update_user(:u, true, null)",
        "select bonnetje_admin_update_user(:u, null, false)",
        "select bonnetje_admin_delete_user(:u)",
    ):
        with pytest.raises(DBAPIError, match="cannot_change_self"):
            async with user_session(admin) as session:
                await session.execute(text(call), {"u": admin})


async def test_delete_user_hands_over_households(
    make_admin: MakeUser, make_user: MakeUser, owner: Owner
) -> None:
    admin = await make_admin("admin")
    gone, stays = await make_user("gone"), await make_user("stays")
    shared = (
        await owner("insert into household (name, created_by) values ('s', $1) returning id", gone)
    )[0]["id"]
    alone = (
        await owner("insert into household (name, created_by) values ('a', $1) returning id", gone)
    )[0]["id"]
    await owner(
        "insert into household_member (household_id, user_id, role)"
        " values ($1, $2, 'owner'), ($1, $3, 'member'), ($4, $2, 'owner')",
        shared,
        gone,
        stays,
        alone,
    )
    await owner(
        "insert into household_invite (token_hash, household_id, created_by, expires_at)"
        " values ($1, $2, $3, now() + interval '1 day')",
        secrets.token_hex(8),
        shared,
        gone,
    )
    await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'r', now(), 1)",
        gone,
    )

    async with user_session(admin) as session:
        await session.execute(text("select bonnetje_admin_delete_user(:u)"), {"u": gone})

    assert await owner("select 1 from app_user where id = $1", gone) == []
    assert await owner("select 1 from receipt where user_id = $1", gone) == []
    assert await owner("select 1 from household where id = $1", alone) == []
    assert [
        tuple(r) for r in await owner("select created_by from household where id = $1", shared)
    ] == [(stays,)]
    assert [
        tuple(r)
        for r in await owner(
            "select user_id, role from household_member where household_id = $1", shared
        )
    ] == [(stays, "owner")]


async def _oidc_user(owner: Owner, email: str, *, verified: bool = True) -> UUID:
    rows = await owner(
        "insert into app_user (oidc_issuer, oidc_subject, email, email_normalized,"
        " email_verified) values ('idp', $1, $2, $3, $4) returning id",
        secrets.token_hex(4),
        email,
        normalize_name(email),
        verified,
    )
    return rows[0]["id"]


async def _link(admin: UUID, local: UUID, oidc: UUID, username: str, email: str) -> None:
    async with user_session(admin) as session:
        await session.execute(
            text("select bonnetje_admin_link_oidc(:l, :o, :u, :e)"),
            {"l": local, "o": oidc, "u": normalize_name(username), "e": normalize_name(email)},
        )


async def test_link_oidc_needs_matching_email_and_empty_account(
    make_admin: MakeUser, owner: Owner
) -> None:
    admin = await make_admin("admin")
    email = f"{secrets.token_hex(4)}@example.com"
    local = await _local_user(owner, "local", email)
    username = (await owner("select username from app_user where id = $1", local))[0][0]
    oidc = await _oidc_user(owner, email.upper())
    other = await _oidc_user(owner, "someone@else.example")

    with pytest.raises(DBAPIError, match="email_mismatch"):
        await _link(admin, local, other, username, "someone@else.example")

    await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, 'r', now(), 1)",
        oidc,
    )
    with pytest.raises(DBAPIError, match="oidc_user_has_data"):
        await _link(admin, local, oidc, username, email)
    await owner("delete from receipt where user_id = $1", oidc)

    subject = (await owner("select oidc_subject from app_user where id = $1", oidc))[0][0]
    await _link(admin, local, oidc, username.upper(), email)
    assert await owner("select 1 from app_user where id = $1", oidc) == []
    rows = await owner("select oidc_issuer, oidc_subject from app_user where id = $1", local)
    assert tuple(rows[0]) == ("idp", subject)


async def test_link_oidc_refusals(make_admin: MakeUser, owner: Owner) -> None:
    admin = await make_admin("admin")
    email = f"{secrets.token_hex(4)}@example.com"
    local = await _local_user(owner, "local", email)
    username = (await owner("select username from app_user where id = $1", local))[0][0]

    unverified = await _oidc_user(owner, email, verified=False)
    with pytest.raises(DBAPIError, match="email_unverified"):
        await _link(admin, local, unverified, username, email)

    disabled = await _oidc_user(owner, email)
    await owner("update app_user set disabled_at = now() where id = $1", disabled)
    with pytest.raises(DBAPIError, match="oidc_user_disabled"):
        await _link(admin, local, disabled, username, email)

    good = await _oidc_user(owner, email)
    for typed_name, typed_email in ((username, "other@example.com"), ("someone", email)):
        with pytest.raises(DBAPIError, match="confirm_mismatch"):
            await _link(admin, local, good, typed_name, typed_email)
    assert await owner("select 1 from app_user where id = $1", good)


async def test_admins_cannot_remove_each_other_at_once(make_admin: MakeUser) -> None:
    first, second = await make_admin("first"), await make_admin("second")
    engine = _sessionmaker().kw["bind"]
    async with engine.connect() as one, engine.connect() as two:
        await one.begin()
        await one.execute(text("select set_config('app.user_id', :id, true)"), {"id": str(first)})
        await one.execute(text("select bonnetje_admin_update_user(:u, null, false)"), {"u": second})
        await two.begin()
        await two.execute(text("select set_config('app.user_id', :id, true)"), {"id": str(second)})
        waiting = asyncio.create_task(
            two.execute(text("select bonnetje_admin_update_user(:u, null, false)"), {"u": first})
        )
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await one.commit()
        with pytest.raises(DBAPIError, match="admin_required"):
            await waiting
        await two.rollback()


async def test_losing_admin_deletes_unused_links(make_admin: MakeUser, owner: Owner) -> None:
    admin, other = await make_admin("admin"), await make_admin("other")
    token_hash = secrets.token_hex(16)
    async with user_session(other) as session:
        await session.execute(
            text(
                "select bonnetje_admin_create_token('invite', null, :t, now() + interval '1 day')"
            ),
            {"t": token_hash},
        )
    async with user_session(admin) as session:
        await session.execute(
            text("select bonnetje_admin_update_user(:u, null, false)"), {"u": other}
        )
    assert await owner("select 1 from auth_token where token_hash = $1", token_hash) == []


async def _make_invite(creator: UUID, token_hash: str) -> None:
    async with user_session(creator) as session:
        await session.execute(
            text(
                "select bonnetje_admin_create_token('invite', null, :t, now() + interval '1 day')"
            ),
            {"t": token_hash},
        )


async def test_deleting_an_admin_deletes_their_unused_links(
    make_admin: MakeUser, owner: Owner
) -> None:
    admin, gone = await make_admin("admin"), await make_admin("gone")
    unused, used = secrets.token_hex(16), secrets.token_hex(16)
    await _make_invite(gone, unused)
    await _make_invite(gone, used)
    await _make_invite(admin, kept := secrets.token_hex(16))
    await owner("update auth_token set used_at = now() where token_hash = $1", used)
    async with user_session(admin) as session:
        await session.execute(text("select bonnetje_admin_delete_user(:u)"), {"u": gone})
    assert await owner("select 1 from auth_token where token_hash = $1", unused) == []
    assert await owner("select 1 from auth_token where token_hash = $1", used) != []
    assert await owner("select 1 from auth_token where token_hash = $1", kept) != []
    async with system_session() as session:
        checked = await session.execute(
            text("select * from bonnetje_check_token(:t)"), {"t": unused}
        )
        assert checked.all() == []


async def test_deleting_own_account_deletes_unused_links(
    make_admin: MakeUser, owner: Owner
) -> None:
    admin, gone = await make_admin("admin"), await make_admin("gone")
    unused = secrets.token_hex(16)
    await _make_invite(gone, unused)
    async with user_session(gone) as session:
        await session.execute(text("select bonnetje_delete_account()"))
    assert await owner("select 1 from app_user where id = $1", gone) == []
    assert await owner("select 1 from auth_token where token_hash = $1", unused) == []
    assert await owner("select 1 from app_user where id = $1", admin) != []


async def test_reset_token_sets_password_once(make_admin: MakeUser, owner: Owner) -> None:
    admin = await make_admin("admin")
    user = await _local_user(owner, "reset")
    token_hash = secrets.token_hex(16)
    async with user_session(admin) as session:
        await session.execute(
            text("select bonnetje_admin_create_token('reset', :u, :t, now() + interval '1 day')"),
            {"u": user, "t": token_hash},
        )
    async with system_session() as session:
        target = await session.execute(
            text("select bonnetje_use_reset(:t, 'new-hash')"), {"t": token_hash}
        )
        assert target.scalar_one() == user
    rows = await owner("select password_hash from user_credential where user_id = $1", user)
    assert rows[0][0] == "new-hash"
    with pytest.raises(DBAPIError, match="token_invalid"):
        async with system_session() as session:
            await session.execute(text("select bonnetje_use_reset(:t, 'again')"), {"t": token_hash})
