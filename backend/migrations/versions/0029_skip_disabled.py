"""The daily sync skips disabled users.

bonnetje_enqueue_daily queued a sync for every linked AH account, so a disabled user's AH
tokens kept being used and their receipts kept being stored. It now leaves out accounts whose
user is disabled. The function is rewritten from its stored definition, so everything else
in it, its owner and its grants stay as they are. The upgrade and the downgrade fail when the
text they replace is not in the function, instead of changing nothing.

Revision ID: 0029_skip_disabled
Revises: 0028_invite_preview
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029_skip_disabled"
down_revision: str | None = "0028_invite_preview"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "bonnetje_enqueue_daily"
OLD = "where a.status = 'ok'\n"
NEW = (
    "where a.status = 'ok'\n"
    "              and not exists (\n"
    "                  select 1 from app_user u\n"
    "                  where u.id = a.user_id and u.disabled_at is not null\n"
    "              )\n"
)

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


def _rewrite(old: str, new: str) -> None:
    op.execute(REWRITE.format(name=_quote(NAME), old=_quote(old), new=_quote(new), raw=NAME))


def upgrade() -> None:
    _rewrite(OLD, NEW)


def downgrade() -> None:
    _rewrite(NEW, OLD)
