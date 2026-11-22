"""Checks the api and worker run before they serve, so a bad setup fails with one clear message."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from bonnetje.config import Settings, get_settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


class StartupError(Exception):
    """The configuration or the database role is not safe to run with."""


def load_settings() -> Settings:
    """Return the process settings, naming the bad variables when they are invalid.

    :return: The cached settings.
    :raises StartupError: When a variable is missing or invalid. The message names variables
        only, never their values.
    """
    try:
        return get_settings()
    except ValidationError as exc:
        names = sorted({f"BONNETJE_{str(err['loc'][0]).upper()}" for err in exc.errors()})
        raise StartupError(
            "Invalid configuration. Fix these environment variables: " + ", ".join(names)
        ) from None


def _head_revision() -> str:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    return head


async def _current_revision(conn: AsyncConnection) -> str | None:
    try:
        async with conn.begin_nested():
            result = await conn.execute(text("select version_num from alembic_version"))
    except DBAPIError:
        return None
    return result.scalar_one_or_none()


async def check_startup(settings: Settings, conn: AsyncConnection) -> None:
    """Check the settings and the database role the process connected as.

    :param settings: The configuration.
    :param conn: A connection made with the same URL the process uses for its sessions.
    :raises StartupError: With one message listing every problem found.
    """
    problems = settings.auth_problems()

    role = (
        await conn.execute(
            text(
                "select rolname, rolsuper or rolbypassrls from pg_roles"
                " where rolname = current_user"
            )
        )
    ).one()
    if role[1]:
        problems.append(
            f"Database role {role[0]!r} can bypass row-level security. Connect as the"
            " unprivileged app role (BONNETJE_DATABASE_URL), not the owner or a superuser."
        )
    owned = (
        (
            await conn.execute(
                text(
                    "select tablename from pg_tables where schemaname = 'public'"
                    " and tableowner = current_user order by tablename"
                )
            )
        )
        .scalars()
        .all()
    )
    if owned:
        problems.append(
            f"Database role {role[0]!r} owns tables in schema public ({', '.join(owned)}), so"
            " row-level security does not bind it. Connect as the app role, not the owner."
        )

    current = await _current_revision(conn)
    head = _head_revision()
    if current != head:
        problems.append(
            f"The database is not at head (at {current or 'no revision'}, expected {head})."
            " Run the migrations first: alembic upgrade head."
        )

    if problems:
        raise StartupError("Startup checks failed:\n- " + "\n- ".join(problems))
