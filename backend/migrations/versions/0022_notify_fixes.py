"""Deleting an account: households the user created but left, and the last admin.

bonnetje_delete_account hands every household the user created to a remaining member, also
one the user is no longer in: an owner first, then the member who joined first. Before it
deletes anything it locks the rows of the active admins and refuses with last_admin when the
user is the only active admin while other users exist, so two admins deleting their accounts
at the same time cannot both succeed.

Revision ID: 0022_notify_fixes
Revises: 0021_ah_refresh_diagnostics
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022_notify_fixes"
down_revision: str | None = "0021_ah_refresh_diagnostics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HEAD = """
create or replace function bonnetje_delete_account()
returns void language plpgsql security definer
set search_path = public, pg_temp as $$
declare
    me uuid := bonnetje_current_user();
    membership record;
    heir uuid;
begin
    if me is null then
        raise exception 'no_user';
    end if;
"""

LAST_ADMIN = """
    perform 1 from app_user where is_admin and disabled_at is null for update;
    if bonnetje_is_last_admin() then
        raise exception 'last_admin';
    end if;
"""

MEMBERSHIPS = """
    for membership in
        select household_id, role from household_member
        where user_id = me
        order by household_id
        for update
    loop
        if membership.role = 'owner' and not exists (
            select 1 from household_member
            where household_id = membership.household_id
              and role = 'owner' and user_id <> me
        ) then
            select user_id into heir from household_member
            where household_id = membership.household_id and user_id <> me
            order by joined_at, user_id
            limit 1;
            if heir is null then
                delete from household where id = membership.household_id;
                continue;
            end if;
            update household_member set role = 'owner'
            where household_id = membership.household_id and user_id = heir;
        end if;
        delete from household_member
        where household_id = membership.household_id and user_id = me;
        update household set created_by = (
            select user_id from household_member
            where household_id = membership.household_id and role = 'owner'
            order by joined_at, user_id
            limit 1
        )
        where id = membership.household_id and created_by = me;
    end loop;
    delete from household h
    where h.created_by = me
      and not exists (select 1 from household_member m where m.household_id = h.id);
"""

CREATED_ELSEWHERE = """
    update household h set created_by = (
        select m.user_id from household_member m
        where m.household_id = h.id
        order by (m.role = 'owner') desc, m.joined_at, m.user_id
        limit 1
    )
    where h.created_by = me;
"""

TAIL = """
    delete from household_invite where created_by = me;
    update household_invite set used_by = null where used_by = me;
    delete from app_user where id = me;
end
$$
"""


def upgrade() -> None:
    op.execute(HEAD + LAST_ADMIN + MEMBERSHIPS + CREATED_ELSEWHERE + TAIL)


def downgrade() -> None:
    op.execute(HEAD + MEMBERSHIPS + TAIL)
