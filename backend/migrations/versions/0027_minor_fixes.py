"""Small fixes to three database functions.

- bonnetje_admin_update_user and bonnetje_delete_account lock the admin rows in the order of
  their ids, so two admins changing admins at once cannot lock them in opposite orders.
- bonnetje_claim_job, when it puts a running job back in the queue, also resets its progress,
  so a queued job does not show the progress of the run that died. It only counts an advisory
  lock as the worker's when the lock is granted (not merely waited for) and belongs to this
  database.

Each function is rewritten from its stored definition, so everything else in it, its owner and
its grants stay as they are. The upgrade and the downgrade fail when the text they replace is
not in the function, instead of changing nothing.

Revision ID: 0027_minor_fixes
Revises: 0026_delete_tokens
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027_minor_fixes"
down_revision: str | None = "0026_delete_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (function name, text it has before, text it has after)
CHANGES = [
    (
        "bonnetje_admin_update_user",
        "perform 1 from app_user where app_user.is_admin for update;",
        "perform 1 from app_user where app_user.is_admin order by app_user.id for update;",
    ),
    (
        "bonnetje_delete_account",
        "perform 1 from app_user where is_admin and disabled_at is null for update;",
        "perform 1 from app_user where is_admin and disabled_at is null order by id for update;",
    ),
    (
        "bonnetje_claim_job",
        "update sync_job j set state = 'queued', started_at = null",
        "update sync_job j set state = 'queued', started_at = null, done = 0, total = null",
    ),
    (
        "bonnetje_claim_job",
        "where l.locktype = 'advisory'",
        "where l.locktype = 'advisory' and l.granted"
        " and l.database = (select oid from pg_database where datname = current_database())",
    ),
]

REWRITE = """
do $do$
declare
    found_oid oid;
    def text;
begin
    select p.oid into found_oid from pg_proc p
    where p.proname = {name} and p.pronamespace = 'public'::regnamespace;
    def := pg_get_functiondef(found_oid);
    if position({old} in def) = 0 then
        raise exception 'the text to replace is not in {raw}';
    end if;
    execute replace(def, {old}, {new});
end
$do$
"""


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _rewrite(name: str, old: str, new: str) -> None:
    op.execute(REWRITE.format(name=_quote(name), old=_quote(old), new=_quote(new), raw=name))


def upgrade() -> None:
    for name, old, new in CHANGES:
        _rewrite(name, old, new)


def downgrade() -> None:
    for name, old, new in reversed(CHANGES):
        _rewrite(name, new, old)
