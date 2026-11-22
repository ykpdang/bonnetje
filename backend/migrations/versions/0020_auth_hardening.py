"""Normalised login names, verified emails, a stored setup token and safer admin changes.

app_user.username_normalized and app_user.email_normalized hold the username and email in
the one form logins compare (NFKC, case-folded with Python's rules; see
bonnetje.login_names). The app computes them, because Postgres' lower() folds some letters
differently. Uniqueness of usernames and of local emails is on these columns, and
bonnetje_login_lookup compares them with an identifier the app normalised the same way.

app_user.email_verified says whether the email is known to belong to the user: for OIDC
users the provider's email_verified claim, for local accounts true only when an admin
entered the email. bonnetje_admin_link_oidc needs a verified OIDC email that matches the
local email, an enabled OIDC account, and the local username and that email typed by the
admin as confirmation.

instance_setting.setup_token_hash is the sha256 of the random token that creates the first
admin. bonnetje_set_setup_token stores one only while no user exists;
bonnetje_create_first_admin clears it. The app role may read only the other columns of
instance_setting.

bonnetje_admin_update_user locks the admin rows first, so two admins cannot demote or
disable each other at the same time, and deletes the unused invite and reset links a user
made once they are disabled or no longer an admin.

bonnetje_reset_names returns the names of the user a reset link is for, so a new password
can be checked against them before the link is used.

Revision ID: 0020_auth_hardening
Revises: 0019_catalogue_accounts
"""

import os
import unicodedata
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_auth_hardening"
down_revision: str | None = "0019_catalogue_accounts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFINER = "language sql security definer set search_path = public, pg_temp"
DEFINER_PLPGSQL = "language plpgsql security definer set search_path = public, pg_temp"

# Rows a user owns that an OIDC account must not have before it is merged into a local one.
_HAS_DATA = """
    exists (select 1 from ah_account where user_id = $2)
    or exists (select 1 from receipt where user_id = $2)
    or exists (select 1 from household_member where user_id = $2)
    or exists (select 1 from household where created_by = $2)
    or exists (select 1 from budget where user_id = $2)
    or exists (select 1 from category_group where user_id = $2)
    or exists (select 1 from line_override where user_id = $2)
"""

FUNCTIONS: dict[str, str] = {
    "bonnetje_create_first_admin(issuer text, subject text, username text,"
    " username_normalized text, email text, email_normalized text, email_verified boolean,"
    " name text, password_hash text)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            created uuid;
        begin
            lock table app_user in exclusive mode;
            if exists (select 1 from app_user) then
                raise exception 'setup_done';
            end if;
            insert into app_user (oidc_issuer, oidc_subject, username, username_normalized,
                                  email, email_normalized, email_verified, display_name,
                                  is_admin)
            values ($1, $2, $3, $4, $5, $6, $7, $8, true)
            returning id into created;
            if $9 is not null then
                insert into user_credential (user_id, password_hash) values (created, $9);
            end if;
            update instance_setting set setup_token_hash = null;
            return created;
        end
        $$""",
    "bonnetje_upsert_user(issuer text, subject text, email text, email_normalized text,"
    " email_verified boolean, name text)": f"""
        returns uuid {DEFINER} as $$
            insert into app_user (oidc_issuer, oidc_subject, email, email_normalized,
                                  email_verified, display_name)
            values ($1, $2, $3, $4, $5, $6)
            on conflict (oidc_issuer, oidc_subject)
            do update set
                email = case when app_user.username is null then excluded.email
                             else app_user.email end,
                email_normalized = case when app_user.username is null
                                        then excluded.email_normalized
                                        else app_user.email_normalized end,
                email_verified = case when app_user.username is null
                                      then excluded.email_verified
                                      else app_user.email_verified end,
                display_name = excluded.display_name
            returning id
        $$""",
    "bonnetje_login_lookup(identifier text)": f"""
        returns table (user_id uuid, password_hash text) stable {DEFINER} as $$
            select u.id, c.password_hash
            from app_user u join user_credential c on c.user_id = u.id
            where u.username_normalized = $1
               or (strpos($1, '@') > 0 and u.username is not null
                   and u.email_normalized = $1)
        $$""",
    "bonnetje_register(invite_hash text, username text, username_normalized text,"
    " email text, email_normalized text, name text, password_hash text)": f"""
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
            insert into app_user (username, username_normalized, email, email_normalized,
                                  display_name)
            values ($2, $3, $4, $5, $6)
            returning id into created;
            insert into user_credential (user_id, password_hash) values (created, $7);
            if $1 is not null then
                update auth_token set used_by = created where token_hash = $1;
            end if;
            return created;
        end
        $$""",
    "bonnetje_reset_names(token_hash text)": f"""
        returns table (username text, email text, display_name text) stable {DEFINER} as $$
            select u.username, u.email, u.display_name
            from auth_token t join app_user u on u.id = t.user_id
            where t.token_hash = $1 and t.kind = 'reset'
              and t.used_at is null and t.expires_at > now()
        $$""",
    "bonnetje_admin_create_user(username text, username_normalized text, email text,"
    " email_normalized text, name text, is_admin boolean)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            created uuid;
        begin
            perform bonnetje_require_admin();
            insert into app_user (username, username_normalized, email, email_normalized,
                                  email_verified, display_name, is_admin)
            values ($1, $2, $3, $4, $3 is not null, $5, $6)
            returning id into created;
            return created;
        end
        $$""",
    "bonnetje_admin_update_user(target uuid, disabled boolean, is_admin boolean)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        begin
            -- Changes that touch admins wait for each other, and the caller is checked
            -- after the wait, so an admin demoted or disabled meanwhile is refused.
            perform 1 from app_user where app_user.is_admin for update;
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
            if $2 or not $3 then
                delete from auth_token t where t.created_by = $1 and t.used_at is null;
            end if;
        end
        $$""",
    "bonnetje_admin_link_oidc(local_user uuid, oidc_user uuid, confirm_username text,"
    " confirm_email text)": f"""
        returns void {DEFINER_PLPGSQL} as $$
        declare
            local_name text;
            local_email text;
            issuer text;
            subject text;
            oidc_email text;
            verified boolean;
            disabled boolean;
        begin
            perform bonnetje_require_admin();
            select u.username_normalized, u.email_normalized into local_name, local_email
            from app_user u
            where u.id = $1 and u.username is not null and u.oidc_issuer is null;
            if not found then
                raise exception 'not_local';
            end if;
            select u.oidc_issuer, u.oidc_subject, u.email_normalized, u.email_verified,
                   u.disabled_at is not null
            into issuer, subject, oidc_email, verified, disabled
            from app_user u
            where u.id = $2 and u.oidc_issuer is not null and u.username is null;
            if not found then
                raise exception 'not_oidc';
            end if;
            if disabled then
                raise exception 'oidc_user_disabled';
            end if;
            if oidc_email is null or not verified then
                raise exception 'email_unverified';
            end if;
            if local_email is null or local_email <> oidc_email then
                raise exception 'email_mismatch';
            end if;
            if $3 is distinct from local_name or $4 is distinct from oidc_email then
                raise exception 'confirm_mismatch';
            end if;
            if {_HAS_DATA} then
                raise exception 'oidc_user_has_data';
            end if;
            delete from app_user where id = $2;
            update app_user set oidc_issuer = issuer, oidc_subject = subject where id = $1;
        end
        $$""",
    "bonnetje_set_setup_token(token_hash text, replace boolean)": f"""
        returns boolean {DEFINER_PLPGSQL} as $$
        begin
            if exists (select 1 from app_user) then
                return false;
            end if;
            update instance_setting set setup_token_hash = $1
            where $2 or setup_token_hash is null;
            return found;
        end
        $$""",
    "bonnetje_setup_token_ok(token_hash text)": f"""
        returns boolean stable {DEFINER} as $$
            select coalesce((select setup_token_hash = $1 from instance_setting), false)
                   and not exists (select 1 from app_user)
        $$""",
}

# Functions this revision replaces, with their bodies from the revisions before it.
PREVIOUS: dict[str, str] = {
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
    "bonnetje_login_lookup(identifier text)": f"""
        returns table (user_id uuid, password_hash text) stable {DEFINER} as $$
            select u.id, c.password_hash
            from app_user u join user_credential c on c.user_id = u.id
            where lower(u.username) = lower($1)
               or (strpos($1, '@') > 0 and u.username is not null
                   and lower(u.email) = lower($1))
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
            if {_HAS_DATA} then
                raise exception 'oidc_user_has_data';
            end if;
            delete from app_user where id = $2;
            update app_user set oidc_issuer = issuer, oidc_subject = subject where id = $1;
        end
        $$""",
}


def _normalize(value: str | None) -> str | None:
    """Normalise a login name the way bonnetje.login_names does at the time of this revision.

    :param value: A username or email, or None.
    :return: The normalised name, or None.
    """
    if value is None:
        return None
    folded = unicodedata.normalize("NFKC", value.strip()).casefold()
    return unicodedata.normalize("NFKC", folded)


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def _create(signature: str, body: str, role: str) -> None:
    op.execute(f"create or replace function {signature} {body}")
    op.execute(f"revoke all on function {signature} from public")
    op.execute(f"grant execute on function {signature} to {role}")


def upgrade() -> None:
    role = _app_role()
    op.add_column("app_user", sa.Column("username_normalized", sa.Text))
    op.add_column("app_user", sa.Column("email_normalized", sa.Text))
    op.add_column(
        "app_user",
        sa.Column("email_verified", sa.Boolean, nullable=False, server_default="false"),
    )
    op.add_column("instance_setting", sa.Column("setup_token_hash", sa.Text))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "select id, username, email from app_user"
            " where username is not null or email is not null"
        )
    ).all()
    for row in rows:
        bind.execute(
            sa.text(
                "update app_user set username_normalized = :username, email_normalized = :email"
                " where id = :id"
            ),
            {"id": row.id, "username": _normalize(row.username), "email": _normalize(row.email)},
        )

    op.execute("drop index app_user_username_key")
    op.execute("drop index app_user_local_email_key")
    op.execute("create unique index app_user_username_key on app_user (username_normalized)")
    op.execute(
        "create unique index app_user_local_email_key on app_user (email_normalized)"
        " where username is not null"
    )
    op.create_check_constraint(
        "app_user_username_normalized",
        "app_user",
        "(username is null) = (username_normalized is null)",
    )
    op.execute(f"revoke select on instance_setting from {role}")
    op.execute(f"grant select (id, registration_open) on instance_setting to {role}")

    for signature in PREVIOUS:
        if signature not in FUNCTIONS:
            op.execute(f"drop function {signature}")
    for signature, body in FUNCTIONS.items():
        _create(signature, body, role)


def downgrade() -> None:
    role = _app_role()
    for signature in reversed(FUNCTIONS):
        if signature not in PREVIOUS:
            op.execute(f"drop function {signature}")
    for signature, body in PREVIOUS.items():
        _create(signature, body, role)

    op.execute(f"revoke select (id, registration_open) on instance_setting from {role}")
    op.execute(f"grant select on instance_setting to {role}")
    op.drop_constraint("app_user_username_normalized", "app_user", type_="check")
    op.execute("drop index app_user_local_email_key")
    op.execute("drop index app_user_username_key")
    op.execute("create unique index app_user_username_key on app_user (lower(username))")
    op.execute(
        "create unique index app_user_local_email_key on app_user (lower(email))"
        " where username is not null"
    )
    op.drop_column("instance_setting", "setup_token_hash")
    op.drop_column("app_user", "email_verified")
    op.drop_column("app_user", "email_normalized")
    op.drop_column("app_user", "username_normalized")
