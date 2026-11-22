"""Crawl failures per page, and no catalogue crawl on the account of a disabled user.

catalogue_crawl.failed lists the pages AH refused even when asked for in smaller pieces, as
objects with category, page and error. catalogue_crawl.stalls counts the slices in a row
that stopped on an error at the same page; after a few, the crawl gives that page up.

bonnetje_catalogue_accounts no longer lists users whose account is disabled.

Revision ID: 0019_catalogue_accounts
Revises: 0018_notifications
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0019_catalogue_accounts"
down_revision: str | None = "0018_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "bonnetje_catalogue_accounts()"


def _replace(condition: str) -> None:
    op.execute(
        f"""
        create or replace function {SIGNATURE}
        returns setof uuid stable language sql security definer
        set search_path = public, pg_temp as $$
            select u.id from app_user u join ah_account a on a.user_id = u.id
            where a.status = 'ok'{condition}
            order by u.created_at, u.id
        $$
        """
    )


def upgrade() -> None:
    op.add_column(
        "catalogue_crawl",
        sa.Column("failed", JSONB, nullable=False, server_default="[]"),
    )
    op.add_column(
        "catalogue_crawl", sa.Column("stalls", sa.Integer, nullable=False, server_default="0")
    )
    _replace(" and u.disabled_at is null")


def downgrade() -> None:
    _replace("")
    op.drop_column("catalogue_crawl", "stalls")
    op.drop_column("catalogue_crawl", "failed")
