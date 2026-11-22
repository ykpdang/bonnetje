"""Requeue a running sync job as soon as its worker is gone.

A sync holds the user's account lock, a Postgres session-level advisory lock (see
bonnetje.sync.lock), for as long as it runs. Postgres releases the lock when the worker's
connection dies, so a running job whose user's lock nobody holds has no worker. The claim
function puts such a job back in the queue and then claims from the queue.

A job is only judged by its lock once it has run for two minutes. The worker marks a job
running before the sync takes the lock, and a job in that gap would otherwise look orphaned
to a second worker. A running job past one hour is requeued whatever the lock says, as a
backstop for a worker that is alive but stuck.

The lock is matched in pg_locks by the key the code uses: hashtext of
"bonnetje-sync:<user id>", which pg_try_advisory_lock takes as one bigint and pg_locks splits
over classid (high half) and objid (low half). Like the other definer functions, the claim
function pins search_path, and only the app role may execute it.

Revision ID: 0008_claim_orphans
Revises: 0007_purge
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0008_claim_orphans"
down_revision: str | None = "0007_purge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "bonnetje_claim_job()"
HEAD = """
    returns table(job_id bigint, user_id uuid) language sql security definer
    set search_path = public, pg_temp as $$
"""
CLAIM = """
        update sync_job j set state = 'running', started_at = now()
        where j.id = (
            select id from sync_job where state = 'queued'
            order by id
            for update skip locked
            limit 1
        )
        returning j.id, j.user_id;
    $$
"""
ONE_HOUR = """
        update sync_job set state = 'queued', started_at = null
        where state = 'running' and started_at < now() - interval '1 hour';
"""
ORPHANED = """
        update sync_job j set state = 'queued', started_at = null
        where j.state = 'running'
          and (
              j.started_at < now() - interval '1 hour'
              or (
                  j.started_at < now() - interval '2 minutes'
                  and not exists (
                      select 1 from pg_locks l
                      where l.locktype = 'advisory'
                        and l.objsubid = 1
                        and ((l.classid::bigint << 32) | l.objid::bigint)
                            = hashtext('bonnetje-sync:' || j.user_id::text)::bigint
                  )
              )
          );

"""


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def _replace(body: str) -> None:
    op.execute(f"create or replace function {SIGNATURE} {HEAD}{body}")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to {_app_role()}")


def upgrade() -> None:
    _replace(ORPHANED + CLAIM)


def downgrade() -> None:
    _replace(ONE_HOUR + "\n" + CLAIM)
