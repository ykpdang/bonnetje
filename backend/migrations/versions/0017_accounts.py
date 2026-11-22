"""Local accounts with passwords, admins, invites, password resets and login throttling.

A user can log in with a password, through OIDC, or both. Local accounts have a username
(unique ignoring case, without "@") and may log in with it or with their email, which is
unique ignoring case among accounts that have a username. A user's OIDC identity is the
(oidc_issuer, oidc_subject) pair, both set or both null.

user_credential holds the argon2id password hash of each local account. auth_token holds
the sha256 of single-use links: invites to register (kind invite) and password resets for
one user (kind reset). Both have row-level security enabled without any policy, and the
app role has no privileges on them, so it reaches them only through the SECURITY DEFINER
functions below. instance_setting is a single row of instance-wide settings that the app
role may read; only bonnetje_admin_set_registration changes it. login_throttle counts
failed logins per account and per client address; it holds no user data and the app role
uses it directly.

The is_admin flag marks admins. The functions named bonnetje_admin_* first check that the
current user (app.user_id) is an enabled admin and raise admin_required otherwise. They
return account metadata only, never receipts or amounts; row-level security on the
per-user tables is unchanged, so an admin's own session sees no other user's data.

bonnetje_create_first_admin works only while app_user is empty. On an existing database
the oldest user becomes an admin, so an upgraded instance has one.

Deleting a user removes their household memberships. A household left without members is
deleted; one left without an owner gets its earliest member as owner; one the user created
is credited to its earliest remaining member. Invites the user created are deleted with
them.

bonnetje_purge_expired also deletes expired, unused links and throttle rows without a
failure in the last day.

Revision ID: 0017_accounts
Revises: 0016_catalogue
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0017_accounts"
down_revision: str | None = "0016_catalogue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
NOW = sa.text("now()")
DEFINER = "language sql security definer set search_path = public, pg_temp"
DEFINER_PLPGSQL = "language plpgsql security definer set search_path = public, pg_temp"

# Rows a user owns that an OIDC account must not have before it is merged into a local one.
_HAS_DATA = """
    exists (select 1 from ah_account where user_id = $1)
    or exists (select 1 from receipt where user_id = $1)
    or exists (select 1 from household_member where user_id = $1)
    or exists (select 1 from household where created_by = $1)
    or exists (select 1 from budget where user_id = $1)
    or exists (select 1 from category_group where user_id = $1)
    or exists (select 1 from line_override where user_id = $1)
"""

FUNCTIONS: dict[str, str] = {
    "bonnetje_is_admin()": f"""
        returns boolean stable {DEFINER} as $$
            select exists (
                select 1 from app_user
                where id = bonnetje_current_user() and is_admin and disabled_at is null
            )
        $$""",
    "bonnetje_require_admin()": f"""
        returns void stable {DEFINER_PLPGSQL} as $$
        begin
            if not bonnetje_is_admin() then
                raise exception 'admin_required' using errcode = '42501';
            end if;
        end
        $$""",
    "bonnetje_needs_setup()": f"""
        returns boolean stable {DEFINER} as $$
            select not exists (select 1 from app_user)
        $$""",
    "bonnetje_create_first_admin(issuer text, subject text, username text, email text,"
    " name text, password_hash text)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            created uuid;
        begin
            lock table app_user in exclusive mode;
            if exists (select 1 from app_user) then
                raise exception 'setup_done';
            end if;
            insert into app_user (oidc_issuer, oidc_subject, username, email, display_name,
                                  is_admin)
            values ($1, $2, $3, $4, $5, true)
            returning id into created;
            if $6 is not null then
                insert into user_credential (user_id, password_hash) values (created, $6);
            end if;
            return created;
        end
        $$""",
    "bonnetje_upsert_user(issuer text, subject text, email text, name text)": f"""
        returns uuid {DEFINER} as $$
            insert into app_user (oidc_issuer, oidc_subject, email, display_name)
            values ($1, $2, $3, $4)
            on conflict (oidc_issuer, oidc_subject)
            do update set
                email = case when app_user.username is null then excluded.email
                             else app_user.email end,
                display_name = excluded.display_name
            returning id
        $$""",
    "bonnetje_mark_login(user_id uuid)": f"""
        returns boolean {DEFINER} as $$
            with marked as (
                update app_user set last_login_at = now()
                where id = $1 and disabled_at is null
                returning 1
            )
            select exists (select 1 from marked)
        $$""",
    "bonnetje_login_lookup(identifier text)": f"""
        returns table (user_id uuid, password_hash text) stable {DEFINER} as $$
            select u.id, c.password_hash
            from app_user u join user_credential c on c.user_id = u.id
            where lower(u.username) = lower($1)
               or (strpos($1, '@') > 0 and u.username is not null
                   and lower(u.email) = lower($1))
        $$""",
    "bonnetje_rehash_password(user_id uuid, old_hash text, new_hash text)": f"""
        returns void {DEFINER} as $$
            update user_credential set password_hash = $3
            where user_id = $1 and password_hash = $2
        $$""",
    "bonnetje_my_password_hash()": f"""
        returns text stable {DEFINER} as $$
            select password_hash from user_credential where user_id = bonnetje_current_user()
        $$""",
    "bonnetje_change_password(password_hash text)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        begin
            update user_credential set password_hash = $1, changed_at = now()
            where user_id = bonnetje_current_user();
            if not found then
                raise exception 'no_password';
            end if;
            delete from web_session where user_id = bonnetje_current_user();
        end
        $$""",
    "bonnetje_register(invite_hash text, username text, email text, name text,"
    " password_hash text)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            created uuid;
        begin
            if $1 is not null then
                update auth_token set used_at = now()
                where token_hash = $1 and kind = 'invite'
                  and used_at is null and expires_at > now();
                if not found then
                    raise exception 'token_invalid';
                end if;
            elsif not (select registration_open from instance_setting) then
                raise exception 'registration_closed';
            end if;
            insert into app_user (username, email, display_name) values ($2, $3, $4)
            returning id into created;
            insert into user_credential (user_id, password_hash) values (created, $5);
            if $1 is not null then
                update auth_token set used_by = created where token_hash = $1;
            end if;
            return created;
        end
        $$""",
    "bonnetje_check_token(token_hash text)": f"""
        returns table (kind text, expires_at timestamptz) stable {DEFINER} as $$
            select t.kind, t.expires_at from auth_token t
            where t.token_hash = $1 and t.used_at is null and t.expires_at > now()
        $$""",
    "bonnetje_use_reset(token_hash text, password_hash text)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            target uuid;
        begin
            update auth_token t set used_at = now(), used_by = t.user_id
            where t.token_hash = $1 and t.kind = 'reset'
              and t.used_at is null and t.expires_at > now()
            returning t.user_id into target;
            if target is null then
                raise exception 'token_invalid';
            end if;
            insert into user_credential (user_id, password_hash) values (target, $2)
            on conflict (user_id) do update
                set password_hash = excluded.password_hash, changed_at = now();
            delete from auth_token t
            where t.kind = 'reset' and t.user_id = target and t.used_at is null;
            delete from web_session where user_id = target;
            return target;
        end
        $$""",
    "bonnetje_admin_users()": f"""
        returns table (
            id uuid, name text, username text, email text, created_at timestamptz,
            last_login_at timestamptz, is_admin boolean, disabled boolean,
            has_password boolean, has_oidc boolean, ah_status text,
            ah_last_sync_at timestamptz, ah_last_sync_error text, job_state text,
            job_error text, job_at timestamptz
        ) stable {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            return query
            select u.id,
                   coalesce(nullif(u.display_name, ''), u.username, u.email, u.id::text),
                   u.username, u.email, u.created_at, u.last_login_at, u.is_admin,
                   u.disabled_at is not null,
                   exists (select 1 from user_credential c where c.user_id = u.id),
                   u.oidc_issuer is not null,
                   a.status, a.last_sync_at, a.last_sync_error,
                   j.state, j.error, j.at
            from app_user u
            left join ah_account a on a.user_id = u.id
            left join lateral (
                select s.state, s.error,
                       coalesce(s.finished_at, s.started_at, s.created_at) as at
                from sync_job s where s.user_id = u.id
                order by s.id desc limit 1
            ) j on true
            order by u.created_at, u.id;
        end
        $$""",
    "bonnetje_admin_create_user(username text, email text, name text, is_admin boolean)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            created uuid;
        begin
            perform bonnetje_require_admin();
            insert into app_user (username, email, display_name, is_admin)
            values ($1, $2, $3, $4)
            returning id into created;
            return created;
        end
        $$""",
    "bonnetje_admin_update_user(target uuid, disabled boolean, is_admin boolean)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            if $1 = bonnetje_current_user() then
                raise exception 'cannot_change_self';
            end if;
            update app_user u set
                disabled_at = case
                    when $2 is null then u.disabled_at
                    when $2 then coalesce(u.disabled_at, now())
                    else null end,
                is_admin = coalesce($3, u.is_admin)
            where u.id = $1;
            if not found then
                raise exception 'user_not_found';
            end if;
            if $2 then
                delete from web_session where user_id = $1;
            end if;
        end
        $$""",
    "bonnetje_admin_delete_user(target uuid)": f"""
        returns void {DEFINER_PLPGSQL} as $$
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
            select coalesce(array_agg(household_id), '{{}}') into joined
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
        $$""",
    "bonnetje_admin_create_token(kind text, target uuid, token_hash text,"
    " expires_at timestamptz)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            if $1 = 'reset' then
                if not exists (select 1 from app_user where id = $2) then
                    raise exception 'user_not_found';
                end if;
                if not exists (
                    select 1 from app_user where id = $2 and username is not null
                ) then
                    raise exception 'not_local';
                end if;
                delete from auth_token t
                where t.kind = 'reset' and t.user_id = $2 and t.used_at is null;
            end if;
            insert into auth_token (token_hash, kind, user_id, created_by, expires_at)
            values ($3, $1, $2, bonnetje_current_user(), $4);
        end
        $$""",
    "bonnetje_admin_link_oidc(local_user uuid, oidc_user uuid)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        declare
            local_email text;
            issuer text;
            subject text;
            oidc_email text;
        begin
            perform bonnetje_require_admin();
            select u.email into local_email from app_user u
            where u.id = $1 and u.username is not null and u.oidc_issuer is null;
            if not found then
                raise exception 'not_local';
            end if;
            select u.oidc_issuer, u.oidc_subject, u.email into issuer, subject, oidc_email
            from app_user u
            where u.id = $2 and u.oidc_issuer is not null and u.username is null;
            if not found then
                raise exception 'not_oidc';
            end if;
            if local_email is null or oidc_email is null
               or lower(local_email) <> lower(oidc_email) then
                raise exception 'email_mismatch';
            end if;
            if {_HAS_DATA.replace("$1", "$2")} then
                raise exception 'oidc_user_has_data';
            end if;
            delete from app_user where id = $2;
            update app_user set oidc_issuer = issuer, oidc_subject = subject where id = $1;
        end
        $$""",
    "bonnetje_admin_set_registration(open boolean)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            update instance_setting set registration_open = $1;
        end
        $$""",
    "bonnetje_admin_format_health()": f"""
        returns table (
            kind text, ah_format text, open_count bigint, last_seen timestamptz,
            last_error text
        ) stable {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            return query
            select u.kind, u.ah_format, count(*),
                   max(u.created_at),
                   (array_agg(u.error order by u.created_at desc))[1]
            from ah_unparsed u
            where u.resolved_at is null
            group by u.kind, u.ah_format
            order by u.kind, u.ah_format nulls first;
        end
        $$""",
    "bonnetje_admin_sync_health()": f"""
        returns table (
            linked bigint, needs_relink bigint, queued bigint, running bigint,
            failed_last_week bigint
        ) stable {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            return query
            select (select count(*) from ah_account),
                   (select count(*) from ah_account where status = 'needs_relink'),
                   (select count(*) from sync_job where state = 'queued'),
                   (select count(*) from sync_job where state = 'running'),
                   (select count(*) from sync_job
                    where state = 'failed' and finished_at > now() - interval '7 days');
        end
        $$""",
    "bonnetje_admin_sync_errors(max_rows int)": f"""
        returns table (user_id uuid, at timestamptz, error text) stable {DEFINER_PLPGSQL} as $$
        begin
            perform bonnetje_require_admin();
            return query
            select s.user_id, s.finished_at, s.error from sync_job s
            where s.state = 'failed'
            order by s.finished_at desc nulls last, s.id desc
            limit $1;
        end
        $$""",
    "bonnetje_purge_expired()": f"""
        returns int {DEFINER} as $$
            with sessions as (
                delete from web_session where expires_at <= now() returning 1
            ), invites as (
                delete from household_invite
                where used_at is null and expires_at <= now()
                returning 1
            ), tokens as (
                delete from auth_token
                where used_at is null and expires_at <= now()
                returning 1
            ), throttles as (
                delete from login_throttle
                where last_failure_at < now() - interval '1 day'
                  and (locked_until is null or locked_until <= now())
                returning 1
            )
            select ((select count(*) from sessions) + (select count(*) from invites)
                    + (select count(*) from tokens) + (select count(*) from throttles))::int
        $$""",
}

# Functions this revision replaces, with their bodies from the revisions before it.
PREVIOUS: dict[str, str] = {
    "bonnetje_upsert_user(issuer text, subject text, email text, name text)": f"""
        returns uuid {DEFINER} as $$
            insert into app_user (oidc_issuer, oidc_subject, email, display_name)
            values ($1, $2, $3, $4)
            on conflict (oidc_issuer, oidc_subject)
            do update set email = excluded.email, display_name = excluded.display_name
            returning id
        $$""",
    "bonnetje_purge_expired()": f"""
        returns int {DEFINER} as $$
            with sessions as (
                delete from web_session where expires_at <= now() returning 1
            ), invites as (
                delete from household_invite
                where used_at is null and expires_at <= now()
                returning 1
            )
            select ((select count(*) from sessions) + (select count(*) from invites))::int
        $$""",
}

# (constraint, column) of the household_invite foreign keys to app_user.
INVITE_KEYS = [
    ("household_invite_created_by_fkey", "created_by"),
    ("household_invite_used_by_fkey", "used_by"),
]


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def _set_invite_keys(on_delete: dict[str, str]) -> None:
    """Recreate the household_invite foreign keys to app_user.

    :param on_delete: The ON DELETE action per column; a column not listed gets none.
    """
    for name, column in INVITE_KEYS:
        op.drop_constraint(name, "household_invite", type_="foreignkey")
        op.create_foreign_key(
            name,
            "household_invite",
            "app_user",
            [column],
            ["id"],
            ondelete=on_delete.get(column),
        )


def upgrade() -> None:
    role = _app_role()
    op.alter_column("app_user", "oidc_issuer", nullable=True)
    op.alter_column("app_user", "oidc_subject", nullable=True)
    op.add_column("app_user", sa.Column("username", sa.Text))
    op.add_column(
        "app_user", sa.Column("is_admin", sa.Boolean, nullable=False, server_default="false")
    )
    op.add_column("app_user", sa.Column("disabled_at", TZ))
    op.add_column("app_user", sa.Column("last_login_at", TZ))
    op.create_check_constraint(
        "app_user_oidc_both_or_none", "app_user", "(oidc_issuer is null) = (oidc_subject is null)"
    )
    op.create_check_constraint(
        "app_user_username_shape",
        "app_user",
        "username is null or (strpos(username, '@') = 0 and length(username) between 1 and 64)",
    )
    op.execute("create unique index app_user_username_key on app_user (lower(username))")
    op.execute(
        "create unique index app_user_local_email_key on app_user (lower(email))"
        " where username is not null"
    )
    op.execute(
        "update app_user set is_admin = true"
        " where id = (select id from app_user order by created_at, id limit 1)"
    )

    op.create_table(
        "user_credential",
        sa.Column(
            "user_id",
            pg.UUID,
            sa.ForeignKey("app_user.id", ondelete="cascade"),
            primary_key=True,
        ),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("changed_at", TZ, nullable=False, server_default=NOW),
    )
    op.create_table(
        "auth_token",
        sa.Column("token_hash", sa.Text, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("user_id", pg.UUID, sa.ForeignKey("app_user.id", ondelete="cascade")),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("app_user.id", ondelete="set null")),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("used_at", TZ),
        sa.Column("used_by", pg.UUID, sa.ForeignKey("app_user.id", ondelete="set null")),
        sa.CheckConstraint("kind in ('invite', 'reset')", name="auth_token_kind"),
        sa.CheckConstraint(
            "(kind = 'reset') = (user_id is not null)", name="auth_token_reset_has_user"
        ),
    )
    op.create_table(
        "instance_setting",
        sa.Column("id", sa.Boolean, primary_key=True, server_default="true"),
        sa.Column("registration_open", sa.Boolean, nullable=False, server_default="false"),
        sa.CheckConstraint("id", name="instance_setting_one_row"),
    )
    op.execute("insert into instance_setting default values")
    op.create_table(
        "login_throttle",
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("last_failure_at", TZ, nullable=False),
        sa.Column("locked_until", TZ),
    )
    for table in ("user_credential", "auth_token"):
        op.execute(f"alter table {table} enable row level security")
        op.execute(f"revoke all on {table} from {role}")
    op.execute(f"revoke all on instance_setting from {role}")
    op.execute(f"grant select on instance_setting to {role}")

    _set_invite_keys({"created_by": "cascade", "used_by": "set null"})

    for signature, body in FUNCTIONS.items():
        op.execute(f"create or replace function {signature} {body}")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to {role}")


def downgrade() -> None:
    for signature in reversed(FUNCTIONS):
        if signature not in PREVIOUS:
            op.execute(f"drop function {signature}")
    for signature, body in PREVIOUS.items():
        op.execute(f"create or replace function {signature} {body}")
    _set_invite_keys({})
    op.drop_table("login_throttle")
    op.drop_table("instance_setting")
    op.drop_table("auth_token")
    op.drop_table("user_credential")
    op.execute("delete from app_user where oidc_issuer is null")
    op.execute("drop index app_user_local_email_key")
    op.execute("drop index app_user_username_key")
    op.drop_constraint("app_user_username_shape", "app_user", type_="check")
    op.drop_constraint("app_user_oidc_both_or_none", "app_user", type_="check")
    op.drop_column("app_user", "last_login_at")
    op.drop_column("app_user", "disabled_at")
    op.drop_column("app_user", "is_admin")
    op.drop_column("app_user", "username")
    op.alter_column("app_user", "oidc_subject", nullable=False)
    op.alter_column("app_user", "oidc_issuer", nullable=False)
