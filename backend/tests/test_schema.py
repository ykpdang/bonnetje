import asyncio
import secrets
from collections.abc import Awaitable, Callable
from uuid import UUID

import asyncpg
import pytest
from alembic import command
from conftest import alembic_config
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from testcontainers.community.postgres import PostgresContainer

from bonnetje.db.engine import make_engine

EXPECTED_TABLES = {
    "app_user",
    "web_session",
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
    "product",
    "taxonomy",
    "product_taxonomy",
    "hq_product",
    "product_size",
    "product_price",
    "personal_price",
    "budget",
    "product_estimate",
    "hq_suggestion",
    "catalogue_product",
    "catalogue_crawl",
    "ah_anonymous_session",
    "user_credential",
    "auth_token",
    "instance_setting",
    "login_throttle",
    "notification_target",
    "notification_setting",
}

INSERT_RECEIPT = text(
    "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents, discount_total_cents)"
    " values (:u, 'r1', now(), 100, 0)"
)


async def test_migration_creates_all_tables(owner_url: str) -> None:
    engine = make_engine(owner_url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text("select table_name from information_schema.tables where table_schema='public'")
            )
            names = {r[0] for r in rows}
    finally:
        await engine.dispose()
    assert EXPECTED_TABLES <= names


async def _admin(dsn: str, sql: str) -> list[str]:
    conn = await asyncpg.connect(dsn)
    try:
        return [row[0] for row in await conn.fetch(sql)]
    finally:
        await conn.close()


SCHEMA_OBJECTS = (
    "select relname::text from pg_class where relnamespace = 'public'::regnamespace"
    " and relkind = 'r' and relname <> 'alembic_version'"
    " union all"
    " select proname::text from pg_proc where pronamespace = 'public'::regnamespace"
)


def test_migrations_round_trip(pg: PostgresContainer) -> None:
    """Upgrade, downgrade to nothing and upgrade again on a database of its own."""
    server = pg.get_connection_url()
    name = f"roundtrip_{secrets.token_hex(4)}"
    dsn = make_url(server).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(server, f"create database {name}"))
    try:
        cfg = alembic_config(dsn)
        command.upgrade(cfg, "head")
        first = sorted(asyncio.run(_admin(dsn, SCHEMA_OBJECTS)))
        command.downgrade(cfg, "base")
        assert asyncio.run(_admin(dsn, SCHEMA_OBJECTS)) == []
        command.upgrade(cfg, "head")
        assert sorted(asyncio.run(_admin(dsn, SCHEMA_OBJECTS))) == first
        assert EXPECTED_TABLES <= set(first)
    finally:
        asyncio.run(_admin(server, f"drop database {name} with (force)"))


async def _admin_rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    conn = await asyncpg.connect(dsn)
    try:
        return [tuple(row) for row in await conn.fetch(sql)]
    finally:
        await conn.close()


def test_size_history_starts_with_the_stored_sizes(pg: PostgresContainer) -> None:
    """Upgrading gives each product with a size one open row that covers all time."""
    server = pg.get_connection_url()
    name = f"sizes_{secrets.token_hex(4)}"
    dsn = make_url(server).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(server, f"create database {name}"))
    try:
        cfg = alembic_config(dsn)
        command.upgrade(cfg, "0008_claim_orphans")
        asyncio.run(
            _admin(
                dsn,
                "insert into product (webshop_id, title, sales_unit_size)"
                " values (1, 'Melk', '1 l'), (2, 'Bananen', null) returning webshop_id",
            )
        )
        command.upgrade(cfg, "head")
        rows = asyncio.run(
            _admin_rows(
                dsn,
                "select webshop_id, sales_unit_size, valid_from = '-infinity', valid_to"
                " from product_size order by webshop_id",
            )
        )
        assert rows == [(1, "1 l", True, None)]
    finally:
        asyncio.run(_admin(server, f"drop database {name} with (force)"))


def test_existing_ah_accounts_become_ios(pg: PostgresContainer) -> None:
    """Upgrading keeps each account's iPhone profile and marks it as linked with iOS."""
    server = pg.get_connection_url()
    name = f"platform_{secrets.token_hex(4)}"
    dsn = make_url(server).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(server, f"create database {name}"))
    try:
        cfg = alembic_config(dsn)
        command.upgrade(cfg, "0012_ah_platform-1")
        asyncio.run(
            _admin(
                dsn,
                "with u as (insert into app_user (oidc_issuer, oidc_subject, email, display_name)"
                " values ('t', 's', 'a@example.com', 'A') returning id)"
                " insert into ah_account (user_id, access_token_enc, refresh_token_enc,"
                " device_model, device_ios) select id, 'a', 'r', 'iPhone15,4', '18.7' from u"
                " returning user_id",
            )
        )
        command.upgrade(cfg, "head")
        rows = asyncio.run(
            _admin_rows(dsn, "select platform, device_model, device_os from ah_account")
        )
        assert rows == [("ios", "iPhone15,4", "18.7")]
    finally:
        asyncio.run(_admin(server, f"drop database {name} with (force)"))


def test_full_detail_migration_keeps_rows(pg: PostgresContainer) -> None:
    """Upgrading to 0011 adds empty detail columns; downgrading removes them and keeps rows."""
    server = pg.get_connection_url()
    name = f"detail_{secrets.token_hex(4)}"
    dsn = make_url(server).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(server, f"create database {name}"))
    try:
        cfg = alembic_config(dsn)
        command.upgrade(cfg, "0010_ah_device")
        asyncio.run(
            _admin(
                dsn,
                "with u as (insert into app_user (oidc_issuer, oidc_subject) values ('t', 's')"
                " returning id), p as (insert into product (webshop_id, title) values (1, 'Melk')"
                " returning webshop_id) insert into receipt"
                " (user_id, ah_receipt_id, purchased_at, total_cents)"
                " select id, 'r1', now(), 100 from u returning id",
            )
        )
        command.upgrade(cfg, "0011_full_detail")
        rows = asyncio.run(
            _admin_rows(
                dsn,
                "select p.was_cents, p.offer, r.store_type, r.extras, r.vat_cents"
                " from product p, receipt r",
            )
        )
        assert rows == [(None, None, None, None, None)]
        rls = asyncio.run(
            _admin_rows(
                dsn,
                "select relname::text, relrowsecurity from pg_class"
                " where relname in ('product_price', 'personal_price') order by relname",
            )
        )
        assert rls == [("personal_price", True), ("product_price", False)]
        command.downgrade(cfg, "0010_ah_device")
        tables = asyncio.run(_admin(dsn, SCHEMA_OBJECTS))
        assert "product_price" not in tables and "personal_price" not in tables
        assert asyncio.run(_admin_rows(dsn, "select title from product")) == [("Melk",)]
        assert asyncio.run(_admin_rows(dsn, "select total_cents from receipt")) == [(100,)]
    finally:
        asyncio.run(_admin(server, f"drop database {name} with (force)"))


def test_login_names_are_normalised_on_upgrade(pg: PostgresContainer) -> None:
    """Upgrading past 0020 fills in the normalised username and email of existing users."""
    server = pg.get_connection_url()
    name = f"names_{secrets.token_hex(4)}"
    dsn = make_url(server).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(server, f"create database {name}"))
    try:
        cfg = alembic_config(dsn)
        command.upgrade(cfg, "0017_accounts")
        asyncio.run(
            _admin(
                dsn,
                "insert into app_user (username, email) values ('Anna', 'Anna@Straße.example')"
                " returning id",
            )
        )
        command.upgrade(cfg, "0020_auth_hardening")
        rows = asyncio.run(
            _admin_rows(dsn, "select username, username_normalized, email_normalized from app_user")
        )
        assert rows == [("Anna", "anna", "anna@strasse.example")]
    finally:
        asyncio.run(_admin(server, f"drop database {name} with (force)"))


async def test_one_open_size_per_product(owner_url: str) -> None:
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("insert into product (webshop_id, title) values (77, 'x')"))
            await conn.execute(
                text(
                    "insert into product_size (webshop_id, sales_unit_size, valid_from)"
                    " values (77, '1 l', '-infinity')"
                )
            )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
                        " values (77, '0,75 l', now())"
                    )
                )
        async with engine.begin() as conn:
            await conn.execute(text("delete from product where webshop_id = 77"))
            left = await conn.scalar(
                text("select count(*) from product_size where webshop_id = 77")
            )
        assert left == 0
    finally:
        await engine.dispose()


async def test_sql_errors_hide_parameters(owner_url: str) -> None:
    engine = make_engine(owner_url)
    try:
        with pytest.raises(DBAPIError) as caught:
            async with engine.connect() as conn:
                await conn.execute(
                    text("select cast(:v as text), 1 / 0"), {"v": "secret@example.com"}
                )
    finally:
        await engine.dispose()
    assert "secret@example.com" not in str(caught.value)


async def test_receipt_unique_per_user(
    owner_url: str, make_user: Callable[[str], Awaitable[UUID]]
) -> None:
    user = await make_user("a")
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(INSERT_RECEIPT, {"u": user})
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(INSERT_RECEIPT, {"u": user})
    finally:
        await engine.dispose()


async def test_override_needs_exactly_one_target(
    owner_url: str, make_user: Callable[[str], Awaitable[UUID]]
) -> None:
    user = await make_user("b")
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("insert into taxonomy (id, name) values (1, 't')"))
            await conn.execute(
                text("insert into category_group (user_id, name) values (:u, 'g')"),
                {"u": user},
            )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "insert into line_override (user_id, hq_id, category_group_id, taxonomy_id)"
                        " select :u, 5, id, 1 from category_group where user_id = :u"
                    ),
                    {"u": user},
                )
    finally:
        await engine.dispose()
