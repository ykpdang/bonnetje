"""Queue at most one automatic sync per account per day.

A failed sync does not set last_sync_at, so the daily enqueue skips accounts whose latest job
was created or finished since the cutoff, whatever its outcome.

Revision ID: 0005_daily_once
Revises: 0004_receipt_stamps
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_daily_once"
down_revision: str | None = "0004_receipt_stamps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HEAD = """
    create or replace function bonnetje_enqueue_daily(since timestamptz)
    returns int language sql security definer set search_path = public, pg_temp as $$
        with queued as (
            insert into sync_job (user_id)
            select a.user_id from ah_account a
            where a.status = 'ok'
              and (a.last_sync_at is null or a.last_sync_at < $1)
"""
TAIL = """
              and not exists (
                  select 1 from sync_job j
                  where j.user_id = a.user_id and j.state in ('queued', 'running')
              )
            on conflict do nothing
            returning 1
        )
        select count(*)::int from queued
    $$
"""
ATTEMPTED = """
              and not exists (
                  select 1 from sync_job j
                  where j.user_id = a.user_id
                    and (j.created_at >= $1 or coalesce(j.finished_at, j.created_at) >= $1)
              )
"""


def upgrade() -> None:
    op.execute(HEAD + ATTEMPTED + TAIL)


def downgrade() -> None:
    op.execute(HEAD + TAIL)
