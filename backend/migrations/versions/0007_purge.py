"""Purge expired login sessions and expired, unused household invites.

The worker calls bonnetje_purge_expired once per pass. It runs as the app role, which has no
user set and so sees no invites through row-level security; this SECURITY DEFINER function
deletes them as the owner. It deletes only rows past their expiry: sessions, and invites
nobody accepted. Used invites stay as a record of who joined. It returns the number of rows
deleted. Like the other definer functions it pins search_path, and only the app role may
execute it.

Revision ID: 0007_purge
Revises: 0006_rebuild
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0007_purge"
down_revision: str | None = "0006_rebuild"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "bonnetje_purge_expired()"
BODY = """
    returns int language sql security definer
    set search_path = public, pg_temp as $$
        with sessions as (
            delete from web_session where expires_at <= now() returning 1
        ), invites as (
            delete from household_invite
            where used_at is null and expires_at <= now()
            returning 1
        )
        select ((select count(*) from sessions) + (select count(*) from invites))::int
    $$
"""


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    op.execute(f"create function {SIGNATURE} {BODY}")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to {_app_role()}")


def downgrade() -> None:
    op.execute(f"drop function {SIGNATURE}")
