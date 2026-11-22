import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fake_apprise import fake_apprise  # noqa: F401
from fastapi import FastAPI
from network_block import BLOCKED  # installs the network block; must precede bonnetje imports
from sqlalchemy import make_url
from testcontainers.community.postgres import PostgresContainer

from bonnetje.api.app import create_app
from bonnetje.api.auth import SESSION_COOKIE, complete_login
from bonnetje.app_settings import EDITABLE
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker
from bonnetje.login_names import normalize_name, normalize_optional
from bonnetje.passwords import hash_password

ClientFactory = Callable[..., Awaitable[httpx.AsyncClient]]

BACKEND_DIR = Path(__file__).resolve().parent.parent
APP_ROLE = "bonnetje_app"
APP_PASSWORD = "bonnetje_app_pw"


@pytest.fixture(autouse=True)
def no_network() -> Iterator[None]:
    """Fail a test that tried to reach a host outside this machine, even if it caught the error."""
    BLOCKED.clear()
    yield
    blocked = list(BLOCKED)
    BLOCKED.clear()
    assert not blocked, f"the test tried to use the network: {blocked}"


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give every test the same settings, from this fixture alone.

    BONNETJE_* variables of the developer's shell and the .env file are ignored.
    """
    for name in [name for name in os.environ if name.upper().startswith("BONNETJE_")]:
        monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("BONNETJE_DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "test-session-secret-" + "x" * 32)
    monkeypatch.setenv("BONNETJE_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _create_app_role(owner_dsn: str) -> None:
    conn = await asyncpg.connect(owner_dsn)
    try:
        await conn.execute(f"create role {APP_ROLE} login nobypassrls password '{APP_PASSWORD}'")
    finally:
        await conn.close()


def alembic_config(owner_dsn: str) -> Config:
    """Return an Alembic config that migrates the database of a plain postgresql:// DSN."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option(
        "sqlalchemy.url", owner_dsn.replace("postgresql://", "postgresql+asyncpg://")
    )
    return cfg


@pytest.fixture(scope="session")
def pg() -> Iterator[PostgresContainer]:
    """A Postgres 17 container with the app role created and all migrations applied."""
    with PostgresContainer("postgres:17", driver=None) as container:
        owner_dsn = container.get_connection_url()
        asyncio.run(_create_app_role(owner_dsn))
        command.upgrade(alembic_config(owner_dsn), "head")
        yield container


@pytest.fixture(scope="session")
def owner_url(pg: PostgresContainer) -> str:
    """SQLAlchemy URL for the container's owner user."""
    return pg.get_connection_url().replace("postgresql://", "postgresql+asyncpg://")


@pytest.fixture(scope="session")
def app_url(pg: PostgresContainer) -> str:
    """SQLAlchemy URL for the unprivileged app role."""
    host = pg.get_container_host_ip()
    port = pg.get_exposed_port(5432)
    return f"postgresql+asyncpg://{APP_ROLE}:{APP_PASSWORD}@{host}:{port}/{pg.dbname}"


@pytest.fixture
def make_user(owner_url: str) -> Callable[[str], Awaitable[UUID]]:
    """Return a coroutine function that inserts a user as the owner and returns its id."""

    async def _make(name: str) -> UUID:
        conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
        try:
            row = await conn.fetchrow(
                "insert into app_user (oidc_issuer, oidc_subject, email, email_normalized,"
                " display_name) values ('test', $1, $2, $3, $1) returning id",
                f"{name}-{Fernet.generate_key().decode()[:8]}",
                f"{name}@example.com",
                normalize_name(f"{name}@example.com"),
            )
        finally:
            await conn.close()
        assert row is not None
        return row["id"]

    return _make


@pytest.fixture
async def clear_app_settings(owner_url: str) -> AsyncIterator[None]:
    """Clear the settings saved on the Admin page before and after the test.

    The tests of one pytest-xdist worker share a database, so every test that saves values
    uses this fixture.
    """
    dsn = owner_url.replace("+asyncpg", "")
    sql = "update instance_setting set " + ", ".join(f"{name} = null" for name in EDITABLE)
    await _admin_execute(dsn, sql)
    yield
    await _admin_execute(dsn, sql)


@pytest.fixture
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point user_session and system_session at the database as the app role."""
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture
async def make_api_client(
    app_db: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[ClientFactory]:
    """Return a coroutine function that makes a client logged in as a new dev-mode user.

    Each client talks to one app in dev mode and sends the CSRF header.
    """
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    get_settings.cache_clear()
    app = create_app(get_settings())
    clients: list[httpx.AsyncClient] = []

    async def _make(name: str = "Dev user") -> httpx.AsyncClient:
        token = await complete_login("dev", f"dev-{uuid4()}", None, name, session_days=30)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            headers={"X-Requested-With": "bonnetje"},
            cookies={SESSION_COOKIE: token},
        )
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.aclose()


@pytest.fixture
async def api_client(make_api_client: ClientFactory) -> httpx.AsyncClient:
    """A client logged in as a new dev-mode user, sending the CSRF header."""
    return await make_api_client()


def unique(name: str) -> str:
    """Return a name no other test uses, for usernames and emails."""
    return f"{name}{secrets.token_hex(4)}"


LocalUserFactory = Callable[..., Awaitable[UUID]]


@pytest.fixture
def make_local_user(owner_url: str) -> LocalUserFactory:
    """Return a coroutine function that inserts a local account as the owner.

    It takes the username and password, and optionally email, admin and disabled.
    """

    async def _make(
        username: str,
        password: str,
        *,
        email: str | None = None,
        admin: bool = False,
        disabled: bool = False,
    ) -> UUID:
        conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
        try:
            user_id = await conn.fetchval(
                "insert into app_user (username, username_normalized, email, email_normalized,"
                " display_name, is_admin, disabled_at)"
                " values ($1, $2, $3, $4, $1, $5, case when $6 then now() end) returning id",
                username,
                normalize_name(username),
                email,
                normalize_optional(email),
                admin,
                disabled,
            )
            await conn.execute(
                "insert into user_credential (user_id, password_hash) values ($1, $2)",
                user_id,
                hash_password(password),
            )
        finally:
            await conn.close()
        return user_id

    return _make


PUBLIC_URL = "https://spend.example"
OIDC_ISSUER = "https://idp.example"


def normal_env(monkeypatch: pytest.MonkeyPatch, *, oidc: bool = True) -> None:
    """Set the environment for normal mode over https, with OIDC unless told otherwise."""
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "normal")
    monkeypatch.setenv("BONNETJE_PUBLIC_URL", PUBLIC_URL)
    if oidc:
        monkeypatch.setenv("BONNETJE_OIDC_ISSUER", OIDC_ISSUER)
        monkeypatch.setenv("BONNETJE_OIDC_CLIENT_ID", "bonnetje")
        monkeypatch.setenv("BONNETJE_OIDC_CLIENT_SECRET", "client-secret")
    get_settings.cache_clear()


@pytest.fixture
async def normal_app(app_db: None, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """An app in normal mode with local accounts and OIDC both enabled."""
    normal_env(monkeypatch)
    return create_app(get_settings())


@pytest.fixture
async def make_client(normal_app: FastAPI) -> AsyncIterator[ClientFactory]:
    """Return a coroutine function that makes a logged-out client of the normal-mode app.

    Clients use https, so Secure cookies are sent, and send the CSRF header.
    """
    clients: list[httpx.AsyncClient] = []

    async def _make() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=normal_app),
            base_url=PUBLIC_URL,
            headers={"X-Requested-With": "bonnetje"},
        )
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.aclose()


async def _admin_execute(dsn: str, sql: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def template_db(pg: PostgresContainer) -> str:
    """The name of a migrated database with no users, to copy for tests that need one."""
    server = pg.get_connection_url()
    name = "empty_template"
    asyncio.run(_admin_execute(server, f"create database {name}"))
    command.upgrade(
        alembic_config(make_url(server).set(database=name).render_as_string(hide_password=False)),
        "head",
    )
    return name


@pytest.fixture
async def empty_db(
    pg: PostgresContainer, template_db: str, app_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[str]:
    """Point the sessions at a fresh, migrated database without users, as the app role.

    :return: The owner's plain postgresql:// DSN of that database.
    """
    server = pg.get_connection_url()
    name = f"empty_{secrets.token_hex(4)}"
    await _admin_execute(server, f"create database {name} template {template_db}")
    monkeypatch.setenv(
        "BONNETJE_DATABASE_URL", make_url(app_url).set(database=name).render_as_string(False)
    )
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield make_url(server).set(database=name).render_as_string(hide_password=False)
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()
    await _admin_execute(server, f"drop database {name} with (force)")
