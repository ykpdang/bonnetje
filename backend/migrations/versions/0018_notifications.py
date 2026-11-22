"""Notifications through Apprise, and deleting an account.

notification_target holds a user's Apprise URLs. A URL carries tokens, so it is stored
encrypted with the same Fernet key as the AH tokens (url_enc); kind is its scheme, the only
part shown back. test_requested_at is set by the API to ask the worker for a test message;
the worker clears it and records tested_at and test_ok.

notification_setting has one row per user: which events they want, when the summaries go
out (weekly_weekday from 0, Monday, to 6, and summary_hour, in Europe/Amsterdam), and what
was already sent. relink_notified_at and failing_notified_at are set when the user was told
and cleared when the problem is gone, so each occurrence is sent once. weekly_sent_at and
monthly_sent_at are the last time a summary went out, starting at the row's creation.

Both tables are readable and writable by their owner only. bonnetje_notification_user_ids
lets the worker, which has no user set, find the users that have a target; it then works
for each user under that user's row-level security. Disabled users are left out, so a
disabled account gets no alerts or summaries.

bonnetje_is_last_admin tells whether the current user is the only active admin while other
users exist, which the API refuses to delete.

bonnetje_delete_account deletes the current user and everything of theirs. Receipts and the
user have no delete policy, and household rows refer to the user without cascading, so this
SECURITY DEFINER function does it. It only ever acts on bonnetje_current_user(). In every
household of the user, a last owner hands the household to the member who joined first; when
nobody else is in it, the household is deleted. Households the user created stay with a
remaining owner as creator. Invites the user created are deleted and the ones they used
lose that link. Everything else cascades from the user row.

Revision ID: 0018_notifications
Revises: 0017_accounts
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0018_notifications"
down_revision: str | None = "0017_accounts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"

FUNCTIONS: dict[str, str] = {
    "bonnetje_notification_user_ids()": """
        returns setof uuid stable language sql security definer
        set search_path = public, pg_temp as $$
            select distinct t.user_id from notification_target t
            join app_user u on u.id = t.user_id
            where u.disabled_at is null
        $$""",
    "bonnetje_is_last_admin()": """
        returns boolean stable language sql security definer
        set search_path = public, pg_temp as $$
            select exists (
                select 1 from app_user me
                where me.id = bonnetje_current_user()
                  and me.is_admin and me.disabled_at is null
            )
            and not exists (
                select 1 from app_user other
                where other.id <> bonnetje_current_user()
                  and other.is_admin and other.disabled_at is null
            )
            and exists (
                select 1 from app_user other where other.id <> bonnetje_current_user()
            )
        $$""",
    "bonnetje_delete_account()": """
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
            delete from household_invite where created_by = me;
            update household_invite set used_by = null where used_by = me;
            delete from app_user where id = me;
        end
        $$""",
}


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    op.execute(
        """
        create table notification_target (
            id uuid primary key default gen_random_uuid(),
            user_id uuid not null references app_user (id) on delete cascade,
            url_enc text not null,
            kind text not null,
            created_at timestamptz not null default now(),
            test_requested_at timestamptz,
            tested_at timestamptz,
            test_ok boolean
        )
        """
    )
    op.execute("create index notification_target_user on notification_target (user_id)")
    op.execute(
        """
        create table notification_setting (
            user_id uuid primary key references app_user (id) on delete cascade,
            notify_relink boolean not null default true,
            notify_sync_failing boolean not null default true,
            weekly_enabled boolean not null default true,
            monthly_enabled boolean not null default false,
            weekly_weekday smallint not null default 0
                constraint notification_weekday check (weekly_weekday between 0 and 6),
            summary_hour smallint not null default 8
                constraint notification_hour check (summary_hour between 0 and 23),
            relink_notified_at timestamptz,
            failing_notified_at timestamptz,
            weekly_sent_at timestamptz not null default now(),
            monthly_sent_at timestamptz not null default now()
        )
        """
    )
    for table in ("notification_target", "notification_setting"):
        op.execute(f"alter table {table} enable row level security")
        op.execute(f"create policy own on {table} for all using ({OWN}) with check ({OWN})")

    role = _app_role()
    for signature, body in FUNCTIONS.items():
        op.execute(f"create function {signature} {body}")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to {role}")


def downgrade() -> None:
    for signature in reversed(FUNCTIONS):
        op.execute(f"drop function {signature}")
    op.execute("drop table notification_setting")
    op.execute("drop table notification_target")
