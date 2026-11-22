"""Record the last failed AH token refresh of each account.

refresh_failed_at is when it failed. refresh_failure says what happened, without tokens: the
code path that refreshed, why it refreshed, how it failed, and AH's HTTP status, error code
and error message.

Revision ID: 0021_ah_refresh_diagnostics
Revises: 0020_auth_hardening
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0021_ah_refresh_diagnostics"
down_revision: str | None = "0020_auth_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ah_account", sa.Column("refresh_failed_at", sa.DateTime(timezone=True)))
    op.add_column("ah_account", sa.Column("refresh_failure", JSONB))


def downgrade() -> None:
    op.drop_column("ah_account", "refresh_failure")
    op.drop_column("ah_account", "refresh_failed_at")
