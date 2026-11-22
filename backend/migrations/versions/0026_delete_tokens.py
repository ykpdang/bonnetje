"""Deleting a user also deletes the invite and reset links they made and nobody used.

Deleting a user set auth_token.created_by to null, so an invite or reset link made by a
deleted admin kept working until it expired. bonnetje_admin_delete_user and
bonnetje_delete_account now delete the user's unused links first. Disabling or demoting an
admin already did this (0020). Everything else in both functions is unchanged.

Revision ID: 0026_delete_tokens
Revises: 0025_receipt_tags
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026_delete_tokens"
down_revision: str | None = "0025_receipt_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DELETE_USER_HEAD = "create or replace function bonnetje_admin_delete_user(target uuid)\n"

DELETE_USER_NEW = """
returns void language plpgsql security definer
set search_path = public, pg_temp as $$
declare
    joined uuid[];
begin
    perform bonnetje_require_admin();
    if $1 = bonnetje_current_user() then
        raise exception 'cannot_change_self';
    end if;
    if not exists (select 1 from app_user where id = $1) then
        raise exception 'user_not_found';
    end if;
    select coalesce(array_agg(household_id), '{}') into joined
    from household_member where user_id = $1;
    delete from household_member where user_id = $1;
    delete from household h
    where (h.id = any(joined) or h.created_by = $1)
      and not exists (select 1 from household_member m where m.household_id = h.id);
    update household_member m set role = 'owner'
    where (m.household_id, m.user_id) in (
        select distinct on (e.household_id) e.household_id, e.user_id
        from household_member e
        where e.household_id = any(joined)
          and not exists (
              select 1 from household_member o
              where o.household_id = e.household_id and o.role = 'owner'
          )
        order by e.household_id, e.joined_at, e.user_id
    );
    update household h set created_by = (
        select m.user_id from household_member m
        where m.household_id = h.id
        order by (m.role = 'owner') desc, m.joined_at, m.user_id
        limit 1
    )
    where h.created_by = $1;
    delete from auth_token where created_by = $1 and used_at is null;
    delete from app_user where id = $1;
end
$$
"""

DELETE_USER_OLD = """
returns void language plpgsql security definer
set search_path = public, pg_temp as $$
declare
    joined uuid[];
begin
    perform bonnetje_require_admin();
    if $1 = bonnetje_current_user() then
        raise exception 'cannot_change_self';
    end if;
    if not exists (select 1 from app_user where id = $1) then
        raise exception 'user_not_found';
    end if;
    select coalesce(array_agg(household_id), '{}') into joined
    from household_member where user_id = $1;
    delete from household_member where user_id = $1;
    delete from household h
    where (h.id = any(joined) or h.created_by = $1)
      and not exists (select 1 from household_member m where m.household_id = h.id);
    update household_member m set role = 'owner'
    where (m.household_id, m.user_id) in (
        select distinct on (e.household_id) e.household_id, e.user_id
        from household_member e
        where e.household_id = any(joined)
          and not exists (
              select 1 from household_member o
              where o.household_id = e.household_id and o.role = 'owner'
          )
        order by e.household_id, e.joined_at, e.user_id
    );
    update household h set created_by = (
        select m.user_id from household_member m
        where m.household_id = h.id
        order by (m.role = 'owner') desc, m.joined_at, m.user_id
        limit 1
    )
    where h.created_by = $1;
    delete from app_user where id = $1;
end
$$
"""

DELETE_ACCOUNT_HEAD = """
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
    delete from auth_token where created_by = me and used_at is null;
    delete from app_user where id = me;
end
$$
"""

OLD_TAIL = """
    delete from household_invite where created_by = me;
    update household_invite set used_by = null where used_by = me;
    delete from app_user where id = me;
end
$$
"""


def upgrade() -> None:
    op.execute(DELETE_USER_HEAD + DELETE_USER_NEW)
    op.execute(DELETE_ACCOUNT_HEAD + LAST_ADMIN + MEMBERSHIPS + CREATED_ELSEWHERE + TAIL)


def downgrade() -> None:
    op.execute(DELETE_USER_HEAD + DELETE_USER_OLD)
    op.execute(DELETE_ACCOUNT_HEAD + LAST_ADMIN + MEMBERSHIPS + CREATED_ELSEWHERE + OLD_TAIL)
