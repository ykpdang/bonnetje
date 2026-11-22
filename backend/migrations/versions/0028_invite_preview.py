"""Show what a household invite link joins before it is used.

Someone who opens an invite link is not yet a member, so row-level security hides the
household and the invite from them. bonnetje_preview_invite looks the invite up as the owner
and returns its state with the household's name and the display name of the member who made
it. It changes nothing. The names come back only while the invite can still be used: 'valid'
for an unused invite before its expiry, 'invalid' for a used or expired one, and no row for an
unknown token. Like the other definer functions it pins search_path, and only the app role may
execute it.

Revision ID: 0028_invite_preview
Revises: 0027_minor_fixes
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0028_invite_preview"
down_revision: str | None = "0027_minor_fixes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "bonnetje_preview_invite(token_hash text)"
BODY = """
    returns table(state text, household_name text, inviter_name text)
    language sql stable security definer
    set search_path = public, pg_temp as $$
        select
            case when valid then 'valid' else 'invalid' end,
            case when valid then h.name end,
            case when valid then coalesce(u.display_name, '') end
        from household_invite i
        join household h on h.id = i.household_id
        left join app_user u on u.id = i.created_by
        cross join lateral (select i.used_at is null and i.expires_at > now() as valid) v
        where i.token_hash = $1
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
