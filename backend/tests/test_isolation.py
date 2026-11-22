"""Row-level security: what the app role can see and change for each user."""

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from bonnetje.config import get_settings
from bonnetje.db.engine import _sessionmaker, system_session, user_session
from bonnetje.sync.lock import account_lock

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]

PER_USER_TABLES = {
    "app_user",
    "ah_account",
    "receipt",
    "receipt_line",
    "receipt_discount",
    "ah_unparsed",
    "category_group",
    "category_group_member",
    "line_override",
    "household",
    "household_member",
    "household_invite",
    "sync_job",
    "personal_price",
    "personal_check",
    "budget",
    "user_credential",
    "auth_token",
    "notification_target",
    "notification_setting",
    "receipt_tag",
    "hidden_alternative",
    "overview_layout",
    "user_store",
}
NO_RLS_TABLES = {
    "web_session",
    "login_throttle",
    "instance_setting",
    "product",
    "taxonomy",
    "product_taxonomy",
    "hq_product",
    "product_price",
    "product_size",
    "product_estimate",
    "hq_suggestion",
    "catalogue_product",
    "catalogue_crawl",
    "ah_anonymous_session",
    "ah_similar",
}
# Tables with a user_id column that are read only before a user is known.
USER_ID_TABLES_WITHOUT_RLS = {"web_session"}


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point user_session and system_session at the database as the app role."""
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture
def owner(owner_url: str) -> Owner:
    """Return a coroutine function that runs one statement as the owner and returns its rows."""
    dsn = owner_url.replace("+asyncpg", "")

    async def _run(sql: str, *args: object) -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return _run


async def _add_receipt(owner: Owner, user: UUID) -> int:
    rows = await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, $2, now(), 1234) returning id",
        user,
        secrets.token_hex(8),
    )
    return rows[0]["id"]


async def _share_household(owner: Owner, a: UUID, b: UUID) -> UUID:
    rows = await owner("insert into household (name, created_by) values ('h', $1) returning id", a)
    household = rows[0]["id"]
    await owner(
        "insert into household_member (household_id, user_id, role)"
        " values ($1, $2, 'owner'), ($1, $3, 'member')",
        household,
        a,
        b,
    )
    return household


async def _count_receipts(user: UUID, of: UUID) -> int:
    async with user_session(user) as s:
        result = await s.execute(text("select count(*) from receipt where user_id = :u"), {"u": of})
        return result.scalar_one()


async def _clear_active_jobs(owner: Owner) -> None:
    await owner("update sync_job set state = 'done' where state in ('queued', 'running')")


async def test_stranger_cannot_read_receipts(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _add_receipt(owner, a)

    async with user_session(b) as s:
        count = (await s.execute(text("select count(*) from receipt"))).scalar_one()
        rows = (await s.execute(text("select * from receipt where user_id = :u"), {"u": a})).all()
    assert count == 0
    assert rows == []
    assert await _count_receipts(a, a) == 1


async def test_stranger_cannot_update_receipts(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    receipt = await _add_receipt(owner, a)

    async with user_session(b) as s:
        updated = (await s.execute(text("update receipt set total_cents = 0 returning id"))).all()
    assert updated == []
    rows = await owner("select total_cents from receipt where id = $1", receipt)
    assert rows[0]["total_cents"] == 1234


async def test_no_user_set_sees_nothing(owner: Owner, make_user: MakeUser) -> None:
    await _add_receipt(owner, await make_user("a"))

    async with system_session() as s:
        count = (await s.execute(text("select count(*) from receipt"))).scalar_one()
    assert count == 0


async def test_household_member_reads_but_cannot_write(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    await _add_receipt(owner, a)

    assert await _count_receipts(b, a) == 1
    async with user_session(b) as s:
        updated = (
            await s.execute(
                text("update receipt set total_cents = 0 where user_id = :u returning id"),
                {"u": a},
            )
        ).all()
        deleted = (
            await s.execute(text("delete from receipt where user_id = :u returning id"), {"u": a})
        ).all()
    assert updated == []
    assert deleted == []
    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(b) as s:
            await s.execute(
                text(
                    "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
                    " values (:u, 'forged', now(), 1)"
                ),
                {"u": a},
            )


async def test_leaving_household_ends_access_both_ways(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    household = await _share_household(owner, a, b)
    await _add_receipt(owner, a)
    await _add_receipt(owner, b)
    assert await _count_receipts(b, a) == 1
    assert await _count_receipts(a, b) == 1

    async with user_session(b) as s:
        left = (
            await s.execute(
                text(
                    "delete from household_member where household_id = :h and user_id = :u"
                    " returning user_id"
                ),
                {"h": household, "u": b},
            )
        ).all()
    assert len(left) == 1
    assert await _count_receipts(b, a) == 0
    assert await _count_receipts(a, b) == 0


async def test_ah_account_owner_only(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    await owner(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc)"
        " values ($1, 'x', 'y')",
        a,
    )

    async with user_session(b) as s:
        seen_by_b = (await s.execute(text("select count(*) from ah_account"))).scalar_one()
    async with user_session(a) as s:
        seen_by_a = (await s.execute(text("select count(*) from ah_account"))).scalar_one()
    assert seen_by_b == 0
    assert seen_by_a == 1


async def _budget_keys(user: UUID) -> set[tuple[str, str | None]]:
    """Return the budgets a user can read, as (owner kind, category key)."""
    async with user_session(user) as s:
        rows = await s.execute(
            text(
                "select case when user_id is null then 'household' else 'user' end, category_key"
                " from budget"
            )
        )
        return {(kind, key) for kind, key in rows}


async def _try_insert_budget(user: UUID, column: str, owner_id: UUID, key: str) -> bool:
    """Insert a budget as a user; return whether row-level security let it through."""
    try:
        async with user_session(user) as s:
            await s.execute(
                text(
                    f"insert into budget ({column}, category_key, amount_cents) values (:o, :k, 1)"
                ),
                {"o": owner_id, "k": key},
            )
    except DBAPIError:
        return False
    return True


async def test_budgets_read_by_scope_and_changed_by_owners(
    owner: Owner, make_user: MakeUser
) -> None:
    a, b, c = await make_user("a"), await make_user("b"), await make_user("c")
    household = await _share_household(owner, a, b)
    await owner(
        "insert into budget (user_id, category_key, amount_cents) values ($1, null, 100)", a
    )
    await owner(
        "insert into budget (household_id, category_key, amount_cents) values ($1, null, 500)",
        household,
    )

    assert await _budget_keys(a) == {("user", None), ("household", None)}
    # A member reads the household's budget, not a co-member's personal one.
    assert await _budget_keys(b) == {("household", None)}
    assert await _budget_keys(c) == set()

    assert await _try_insert_budget(a, "household_id", household, "ah:1")
    assert not await _try_insert_budget(b, "household_id", household, "ah:2")
    assert not await _try_insert_budget(b, "user_id", a, "ah:3")
    assert await _try_insert_budget(b, "user_id", b, "ah:4")

    async with user_session(b) as s:
        changed = await s.execute(text("update budget set amount_cents = 1"))
        deleted = await s.execute(text("delete from budget where household_id is not null"))
    # b changed only their own row and deleted none of the household's.
    assert getattr(changed, "rowcount", None) == 1
    assert getattr(deleted, "rowcount", None) == 0


async def test_hidden_alternatives_are_seen_and_changed_by_their_user_only(
    owner: Owner, make_user: MakeUser
) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    insert = text(
        "insert into hidden_alternative (user_id, webshop_id, alternative_webshop_id)"
        " values (:u, 1, 2)"
    )
    async with user_session(a) as s:
        await s.execute(insert, {"u": a})

    async with user_session(b) as s:
        seen = (await s.execute(text("select count(*) from hidden_alternative"))).scalar_one()
        deleted = await s.execute(text("delete from hidden_alternative"))
    # Not even a household member sees or removes another user's hidden suggestions.
    assert seen == 0
    assert getattr(deleted, "rowcount", None) == 0
    with pytest.raises(DBAPIError):
        async with user_session(b) as s:
            await s.execute(insert, {"u": a})
    rows = await owner(
        "select user_id from hidden_alternative where user_id = any($1::uuid[])", [a, b]
    )
    assert [row["user_id"] for row in rows] == [a]


async def test_overview_layouts_are_seen_and_changed_by_their_user_only(
    owner: Owner, make_user: MakeUser
) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    insert = text(
        "insert into overview_layout (user_id, layout) values (:u, '{\"version\": 1}'::jsonb)"
    )
    async with user_session(a) as s:
        await s.execute(insert, {"u": a})

    async with user_session(b) as s:
        seen = (await s.execute(text("select count(*) from overview_layout"))).scalar_one()
        changed = await s.execute(text("update overview_layout set layout = '{}'::jsonb"))
        deleted = await s.execute(text("delete from overview_layout"))
    # Not even a household member sees, changes or removes another user's layout.
    assert seen == 0
    assert getattr(changed, "rowcount", None) == 0
    assert getattr(deleted, "rowcount", None) == 0
    with pytest.raises(DBAPIError):
        async with user_session(b) as s:
            await s.execute(insert, {"u": a})
    rows = await owner(
        "select user_id, layout from overview_layout where user_id = any($1::uuid[])", [a, b]
    )
    assert [(row["user_id"], row["layout"]) for row in rows] == [(a, '{"version": 1}')]


async def test_one_budget_per_owner_and_key(owner: Owner, make_user: MakeUser) -> None:
    a = await make_user("a")
    await owner("insert into budget (user_id, category_key, amount_cents) values ($1, null, 1)", a)
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner(
            "insert into budget (user_id, category_key, amount_cents) values ($1, null, 2)", a
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner("insert into budget (category_key, amount_cents) values ('ah:1', 2)")


async def _accept(user: UUID, token_hash: str) -> UUID:
    async with user_session(user) as s:
        result = await s.execute(text("select bonnetje_accept_invite(:t)"), {"t": token_hash})
        return result.scalar_one()


async def test_invite_accept_once(owner: Owner, make_user: MakeUser) -> None:
    a, b, c = await make_user("a"), await make_user("b"), await make_user("c")
    rows = await owner("insert into household (name, created_by) values ('h', $1) returning id", a)
    household = rows[0]["id"]
    await owner(
        "insert into household_member (household_id, user_id, role) values ($1, $2, 'owner')",
        household,
        a,
    )
    valid, expired = secrets.token_hex(16), secrets.token_hex(16)
    await owner(
        "insert into household_invite (token_hash, household_id, created_by, expires_at)"
        " values ($1, $3, $4, now() + interval '1 day'), ($2, $3, $4, now() - interval '1 day')",
        valid,
        expired,
        household,
        a,
    )

    assert await _accept(b, valid) == household
    async with user_session(b) as s:
        role = (
            await s.execute(text("select role from household_member where user_id = :u"), {"u": b})
        ).scalar_one()
    assert role == "member"

    for token in (valid, expired, secrets.token_hex(16)):
        with pytest.raises(DBAPIError, match="invite_invalid") as err:
            await _accept(c, token)
        assert getattr(err.value.orig, "sqlstate", None) == "P0001"


async def test_claim_job_skip_locked(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    await owner("insert into sync_job (user_id) values ($1)", user)

    claim = text("select * from bonnetje_claim_job()")
    async with system_session() as first:
        first_rows = (await first.execute(claim)).all()
        async with system_session() as second:
            second_rows = (await second.execute(claim)).all()
    claimed = [*first_rows, *second_rows]
    assert len(claimed) == 1
    assert claimed[0].user_id == user


async def test_app_role_cannot_bypass(make_user: MakeUser) -> None:
    async with user_session(await make_user("a")) as s:
        row = (
            await s.execute(
                text("select current_user, rolbypassrls from pg_roles where rolname = current_user")
            )
        ).one()
    assert row.current_user == "bonnetje_app"
    assert row.rolbypassrls is False


async def test_rls_enabled_on_per_user_tables(owner: Owner) -> None:
    rows = await owner(
        "select relname, relrowsecurity from pg_class"
        " where relnamespace = 'public'::regnamespace and relkind = 'r'"
    )
    enabled = {r["relname"] for r in rows if r["relrowsecurity"]}
    assert PER_USER_TABLES <= enabled
    assert not (NO_RLS_TABLES & enabled)


async def test_every_user_id_table_has_rls(owner: Owner) -> None:
    rows = await owner(
        "select c.relname, c.relrowsecurity from pg_class c"
        " join information_schema.columns col"
        "   on col.table_schema = 'public' and col.table_name = c.relname"
        " where c.relnamespace = 'public'::regnamespace and c.relkind = 'r'"
        "   and col.column_name = 'user_id'"
    )
    without_rls = {row["relname"] for row in rows if not row["relrowsecurity"]}
    assert rows
    assert without_rls == USER_ID_TABLES_WITHOUT_RLS


async def test_every_definer_function_pins_its_search_path_and_is_not_public(
    owner: Owner,
) -> None:
    rows = await owner(
        "select p.proname, p.proconfig, has_function_privilege('public', p.oid, 'execute') as pub"
        " from pg_proc p where p.prosecdef and p.pronamespace = 'public'::regnamespace"
    )
    assert rows
    for row in rows:
        config = [str(item).replace(" ", "") for item in row["proconfig"] or []]
        assert config == ["search_path=public,pg_temp"], row["proname"]
        assert row["pub"] is False, row["proname"]


async def test_admin_rows_are_locked_in_the_order_of_their_ids(owner: Owner) -> None:
    for name in ("bonnetje_admin_update_user", "bonnetje_delete_account"):
        rows = await owner(
            "select pg_get_functiondef(p.oid) as def from pg_proc p"
            " where p.proname = $1 and p.pronamespace = 'public'::regnamespace",
            name,
        )
        assert "order by app_user.id for update" in rows[0]["def"] or (
            "order by id for update" in rows[0]["def"]
        ), name


async def test_receipts_cannot_be_deleted(owner: Owner, make_user: MakeUser) -> None:
    a = await make_user("a")
    await _add_receipt(owner, a)

    async with user_session(a) as s:
        deleted = (await s.execute(text("delete from receipt returning id"))).all()
    assert deleted == []
    assert await _count_receipts(a, a) == 1


async def test_household_creator_becomes_owner(make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    insert_member = text(
        "insert into household_member (household_id, user_id, role) values (:h, :u, 'owner')"
    )

    async with user_session(a) as s:
        household = (
            await s.execute(
                text("insert into household (name, created_by) values ('h', :u) returning id"),
                {"u": a},
            )
        ).scalar_one()
        await s.execute(insert_member, {"h": household, "u": a})
    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(b) as s:
            await s.execute(insert_member, {"h": household, "u": b})
    async with user_session(b) as s:
        seen_by_b = (await s.execute(text("select count(*) from household"))).scalar_one()
    assert seen_by_b == 0


async def test_upsert_user_is_stable(owner: Owner) -> None:
    subject = secrets.token_hex(8)
    upsert = text("select bonnetje_upsert_user('iss', :s, :e, lower(:e), :v, 'Name')")

    async with system_session() as s:
        first = (
            await s.execute(upsert, {"s": subject, "e": "old@example.com", "v": True})
        ).scalar_one()
        second = (
            await s.execute(upsert, {"s": subject, "e": "New@example.com", "v": False})
        ).scalar_one()
    assert first == second
    rows = await owner(
        "select email, email_normalized, email_verified from app_user where id = $1", first
    )
    assert tuple(rows[0]) == ("New@example.com", "new@example.com", False)


async def test_enqueue_daily(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    due, fresh, relink = await make_user("due"), await make_user("fresh"), await make_user("rl")
    await owner(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, status,"
        " last_sync_at) values ($1, 'x', 'y', 'ok', now() - interval '1 day'),"
        " ($2, 'x', 'y', 'ok', now()), ($3, 'x', 'y', 'needs_relink', null)",
        due,
        fresh,
        relink,
    )
    enqueue = text("select bonnetje_enqueue_daily(now() - interval '1 hour')")

    async with system_session() as s:
        queued = (await s.execute(enqueue)).scalar_one()
    async with system_session() as s:
        again = (await s.execute(enqueue)).scalar_one()
    rows = await owner(
        "select user_id from sync_job where state = 'queued' and user_id = any($1::uuid[])",
        [due, fresh, relink],
    )
    assert [r["user_id"] for r in rows] == [due]
    assert queued >= 1
    assert again == 0


async def test_enqueue_daily_skips_disabled_users(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    active, disabled = await make_user("active"), await make_user("disabled")
    await owner("update app_user set disabled_at = now() where id = $1", disabled)
    await owner(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, status,"
        " last_sync_at) values ($1, 'x', 'y', 'ok', null), ($2, 'x', 'y', 'ok', null)",
        active,
        disabled,
    )
    async with system_session() as s:
        await s.execute(text("select bonnetje_enqueue_daily(now() - interval '1 hour')"))
    rows = await owner(
        "select user_id from sync_job where state = 'queued' and user_id = any($1::uuid[])",
        [active, disabled],
    )
    assert [r["user_id"] for r in rows] == [active]


async def test_claim_requeues_stale_running(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    rows = await owner(
        "insert into sync_job (user_id, state, started_at)"
        " values ($1, 'running', now() - interval '2 hours') returning id",
        user,
    )

    async with system_session() as s:
        claimed = (await s.execute(text("select * from bonnetje_claim_job()"))).one()
    assert claimed.job_id == rows[0]["id"]
    state = await owner(
        "select state, started_at > now() - interval '1 minute' as fresh"
        " from sync_job where id = $1",
        claimed.job_id,
    )
    assert state[0]["state"] == "running"
    assert state[0]["fresh"] is True


async def _running_job(owner: Owner, user: UUID, started: str) -> int:
    rows = await owner(
        "insert into sync_job (user_id, state, started_at)"
        f" values ($1, 'running', now() - interval '{started}') returning id",
        user,
    )
    return rows[0]["id"]


async def test_claim_requeues_running_job_without_lock(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    job = await _running_job(owner, user, "5 minutes")

    async with system_session() as s:
        claimed = (await s.execute(text("select * from bonnetje_claim_job()"))).one()
    assert claimed.job_id == job
    state = await owner(
        "select state, started_at > now() - interval '1 minute' as fresh"
        " from sync_job where id = $1",
        job,
    )
    assert (state[0]["state"], state[0]["fresh"]) == ("running", True)


async def test_requeued_job_forgets_the_progress_of_the_dead_run(
    owner: Owner, make_user: MakeUser
) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    job = await _running_job(owner, user, "5 minutes")
    await owner("update sync_job set done = 5, total = 10 where id = $1", job)

    async with system_session() as s:
        claimed = (await s.execute(text("select * from bonnetje_claim_job()"))).one()
    assert claimed.job_id == job
    state = await owner("select done, total from sync_job where id = $1", job)
    assert (state[0]["done"], state[0]["total"]) == (0, None)


async def test_claim_leaves_running_job_whose_lock_is_held(
    owner: Owner, make_user: MakeUser
) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    job = await _running_job(owner, user, "5 minutes")

    async with account_lock(user):
        async with system_session() as s:
            claimed = (await s.execute(text("select * from bonnetje_claim_job()"))).first()
    assert claimed is None
    state = await owner("select state from sync_job where id = $1", job)
    assert state[0]["state"] == "running"


async def test_claim_leaves_job_started_moments_ago(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    user = await make_user("a")
    job = await _running_job(owner, user, "1 second")

    async with system_session() as s:
        claimed = (await s.execute(text("select * from bonnetje_claim_job()"))).first()
    assert claimed is None
    state = await owner("select state from sync_job where id = $1", job)
    assert state[0]["state"] == "running"


async def test_finish_job_records_outcome(owner: Owner, make_user: MakeUser) -> None:
    await _clear_active_jobs(owner)
    ok_user, bad_user = await make_user("ok"), await make_user("bad")
    rows = await owner(
        "insert into sync_job (user_id, state, started_at)"
        " values ($1, 'running', now()), ($2, 'running', now()) returning id",
        ok_user,
        bad_user,
    )
    ok_job, bad_job = rows[0]["id"], rows[1]["id"]

    async with system_session() as s:
        await s.execute(text("select bonnetje_finish_job(:j, null)"), {"j": ok_job})
        await s.execute(text("select bonnetje_finish_job(:j, 'boom')"), {"j": bad_job})
    done = await owner(
        "select id, state, error, finished_at is not null as finished from sync_job"
        " where id = any($1::bigint[]) order by id",
        [ok_job, bad_job],
    )
    assert [(r["state"], r["error"], r["finished"]) for r in done] == [
        ("done", None, True),
        ("failed", "boom", True),
    ]


INSERT_MEMBER = text(
    "insert into household_member (household_id, user_id, role) values (:h, :u, 'member')"
)


async def test_owner_cannot_add_a_stranger(owner: Owner, make_user: MakeUser) -> None:
    a, stranger = await make_user("a"), await make_user("v")
    rows = await owner("insert into household (name, created_by) values ('h', $1) returning id", a)
    household = rows[0]["id"]
    await owner(
        "insert into household_member (household_id, user_id, role) values ($1, $2, 'owner')",
        household,
        a,
    )
    await _add_receipt(owner, stranger)

    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(a) as s:
            await s.execute(INSERT_MEMBER, {"h": household, "u": stranger})
    assert await _count_receipts(a, stranger) == 0


async def test_owner_cannot_readd_member_who_left(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    household = await _share_household(owner, a, b)
    await _add_receipt(owner, b)
    async with user_session(b) as s:
        await s.execute(
            text("delete from household_member where household_id = :h and user_id = :u"),
            {"h": household, "u": b},
        )

    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(a) as s:
            await s.execute(INSERT_MEMBER, {"h": household, "u": b})
    assert await _count_receipts(a, b) == 0


async def test_owner_cannot_repoint_member_row(owner: Owner, make_user: MakeUser) -> None:
    a, b, stranger = await make_user("a"), await make_user("b"), await make_user("v")
    household = await _share_household(owner, a, b)

    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a) as s:
            await s.execute(
                text(
                    "update household_member set user_id = :v"
                    " where household_id = :h and user_id = :b"
                ),
                {"v": stranger, "h": household, "b": b},
            )


async def test_only_owner_changes_roles(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    household = await _share_household(owner, a, b)
    set_role = text(
        "update household_member set role = :r where household_id = :h and user_id = :u"
        " returning user_id"
    )

    async with user_session(b) as s:
        by_member = (await s.execute(set_role, {"r": "member", "h": household, "u": a})).all()
    async with user_session(a) as s:
        by_owner = (await s.execute(set_role, {"r": "owner", "h": household, "u": b})).all()
    assert by_member == []
    assert len(by_owner) == 1
    rows = await owner(
        "select user_id, role from household_member where household_id = $1", household
    )
    assert {r["user_id"]: r["role"] for r in rows} == {a: "owner", b: "owner"}


async def test_cannot_attach_rows_to_anothers_receipt(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    receipt = await _add_receipt(owner, a)
    inserts = (
        "insert into receipt_line (receipt_id, user_id, line_no, name, quantity, amount_cents)"
        " values (:r, :u, 1, 'x', 1, 1)",
        "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
        " values (:r, :u, 't', 'x', 1)",
    )

    for sql in inserts:
        with pytest.raises(IntegrityError):
            async with user_session(b) as s:
                await s.execute(text(sql), {"r": receipt, "u": b})
        async with user_session(a) as s:
            await s.execute(text(sql), {"r": receipt, "u": a})


async def test_cannot_use_anothers_category_group(owner: Owner, make_user: MakeUser) -> None:
    a, b = await make_user("a"), await make_user("b")
    rows = await owner(
        "insert into category_group (user_id, name) values ($1, 'g') returning id", a
    )
    group = rows[0]["id"]
    inserts = (
        "insert into category_group_member (group_id, user_id, taxonomy_id) values (:g, :u, 7)",
        "insert into line_override (user_id, hq_id, category_group_id) values (:u, 7, :g)",
    )

    for sql in inserts:
        with pytest.raises(IntegrityError):
            async with user_session(b) as s:
                await s.execute(text(sql), {"g": group, "u": b})
        async with user_session(a) as s:
            await s.execute(text(sql), {"g": group, "u": a})


async def test_my_store_is_seen_and_changed_by_its_user_only(
    owner: Owner, make_user: MakeUser
) -> None:
    a, b = await make_user("a"), await make_user("b")
    await _share_household(owner, a, b)
    await owner(
        "insert into ah_store (id, fetched_at) values (90001, now()), (90002, now())"
        " on conflict do nothing"
    )
    insert = text("insert into user_store (user_id, store_id) values (:u, 90001)")
    async with user_session(a) as s:
        await s.execute(insert, {"u": a})

    async with user_session(b) as s:
        seen = (await s.execute(text("select count(*) from user_store"))).scalar_one()
        changed = await s.execute(text("update user_store set store_id = 90002"))
        deleted = await s.execute(text("delete from user_store"))
    # Not even a household member sees or changes another user's store.
    assert seen == 0
    assert getattr(changed, "rowcount", None) == 0
    assert getattr(deleted, "rowcount", None) == 0
    with pytest.raises(DBAPIError):
        async with user_session(b) as s:
            await s.execute(insert, {"u": a})
    # The worker learns which stores were chosen, but not by whom.
    async with system_session() as s:
        chosen = (await s.execute(text("select * from bonnetje_chosen_stores()"))).scalars().all()
    assert 90001 in chosen
    assert 90002 not in chosen
    rows = await owner(
        "select user_id, store_id from user_store where user_id = any($1::uuid[])", [a, b]
    )
    assert [(row["user_id"], row["store_id"]) for row in rows] == [(a, 90001)]
