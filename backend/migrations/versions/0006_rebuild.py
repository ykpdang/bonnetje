"""List every user for the rebuild command.

The rebuild runs as the app role, which sees only one user's rows at a time. This SECURITY
DEFINER function lists all user ids, so the rebuild can open a user session for each. It
returns ids only, no other user data. Like the other definer functions it pins search_path,
and only the app role may execute it.

Revision ID: 0006_rebuild
Revises: 0005_daily_once
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0006_rebuild"
down_revision: str | None = "0005_daily_once"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "bonnetje_all_user_ids()"
BODY = """
    returns setof uuid stable language sql security definer
    set search_path = public, pg_temp as $$
        select id from app_user order by id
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
