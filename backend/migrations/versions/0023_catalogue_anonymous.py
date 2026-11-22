"""The catalogue crawl uses an anonymous AH session of its own.

ah_anonymous_session is a single row holding the instance's anonymous AH tokens (encrypted
like the tokens of linked accounts) and the device profile and installation id the crawl
presents itself with. It belongs to no user, holds no user data and has no row-level
security; the app role uses it directly.

The crawl no longer borrows a user's AH account, so bonnetje_catalogue_accounts is dropped.

Revision ID: 0023_catalogue_anonymous
Revises: 0022_notify_fixes
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023_catalogue_anonymous"
down_revision: str | None = "0022_notify_fixes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)

SIGNATURE = "bonnetje_catalogue_accounts()"
BODY = """
    returns setof uuid stable language sql security definer
    set search_path = public, pg_temp as $$
        select u.id from app_user u join ah_account a on a.user_id = u.id
        where a.status = 'ok' and u.disabled_at is null
        order by u.created_at, u.id
    $$
"""


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    op.create_table(
        "ah_anonymous_session",
        sa.Column("id", sa.Boolean, primary_key=True, server_default="true"),
        sa.Column("access_token_enc", sa.Text, nullable=False),
        sa.Column("refresh_token_enc", sa.Text, nullable=False),
        sa.Column("access_expires_at", TZ),
        sa.Column("platform", sa.Text, nullable=False),
        sa.Column("device_model", sa.Text, nullable=False),
        sa.Column("device_os", sa.Text, nullable=False),
        sa.Column("installation_id", sa.Text, nullable=False),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("renewed_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("id", name="ah_anonymous_session_one_row"),
        sa.CheckConstraint("platform in ('ios', 'android')", name="ah_anonymous_session_platform"),
    )
    op.execute(f"drop function {SIGNATURE}")


def downgrade() -> None:
    op.execute(f"create function {SIGNATURE} {BODY}")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to {_app_role()}")
    op.drop_table("ah_anonymous_session")
