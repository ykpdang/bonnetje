"""Row-level security and household visibility.

Every per-user table has row-level security enabled. The app role (from
BONNETJE_DB_APP_ROLE, default bonnetje_app) is not the table owner and has no
BYPASSRLS, so the policies below bind it. With no app.user_id set,
bonnetje_current_user() is null and no policy matches, so no per-user rows are
visible.

RLS is enabled but not forced. Forcing would subject the table owner to the
policies too, and the SECURITY DEFINER functions run as the owner: they must
read and write across users (claiming jobs, accepting invites, creating users)
where no policy would let them through. Setting row_security to off does not
help a non-superuser owner; it makes filtered queries fail instead. The owner
is only used for migrations and by those functions. Policies apply to every
role, so any other non-owner role is bound the same way as the app role.

The functions pin search_path, so a caller cannot redirect the table names
they use. EXECUTE is revoked from PUBLIC and granted to the app role only.

Policies on household and household_member read membership through SECURITY
DEFINER helpers. A policy on household_member that queried household_member
directly would recurse. A household with no members yet is visible to its
creator, and the creator may add themselves as its owner. That lets
"insert into household ... returning id" and the first owner row go through.

That owner row is the only household_member row the app role can insert.
Everyone else joins through bonnetje_accept_invite, so nobody can be added to a
household, and have their data shown to it, without accepting an invite. The
app role can update only the role column, and only in households it owns, so
an existing row cannot be pointed at another user.

Foreign keys ignore row-level security. Rows that belong to a receipt or a
category group therefore reference it by (id, user_id), so they can only point
at a parent with the same owner.

receipt has no DELETE policy: receipts are never deleted locally. Their lines
and discounts can be deleted by their owner, so a receipt can be rebuilt.

Revision ID: 0002_rls
Revises: 0001_initial
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0002_rls"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFINER = "language sql security definer set search_path = public, pg_temp"
DEFINER_PLPGSQL = "language plpgsql security definer set search_path = public, pg_temp"

FUNCTIONS: dict[str, str] = {
    "bonnetje_current_user()": f"""
        returns uuid stable {DEFINER} as $$
            select nullif(current_setting('app.user_id', true), '')::uuid
        $$""",
    "bonnetje_my_household_ids()": f"""
        returns setof uuid stable {DEFINER} as $$
            select household_id from household_member where user_id = bonnetje_current_user()
        $$""",
    "bonnetje_owned_household_ids()": f"""
        returns setof uuid stable {DEFINER} as $$
            select household_id from household_member
            where user_id = bonnetje_current_user() and role = 'owner'
        $$""",
    "bonnetje_household_has_members(household_id uuid)": f"""
        returns boolean stable {DEFINER} as $$
            select exists (select 1 from household_member where household_id = $1)
        $$""",
    "bonnetje_visible_user_ids()": f"""
        returns setof uuid stable {DEFINER} as $$
            select bonnetje_current_user() where bonnetje_current_user() is not null
            union
            select other.user_id
            from household_member mine
            join household_member other on other.household_id = mine.household_id
            where mine.user_id = bonnetje_current_user()
        $$""",
    "bonnetje_upsert_user(issuer text, subject text, email text, name text)": f"""
        returns uuid {DEFINER} as $$
            insert into app_user (oidc_issuer, oidc_subject, email, display_name)
            values ($1, $2, $3, $4)
            on conflict (oidc_issuer, oidc_subject)
            do update set email = excluded.email, display_name = excluded.display_name
            returning id
        $$""",
    "bonnetje_accept_invite(token_hash text)": f"""
        returns uuid {DEFINER_PLPGSQL} as $$
        declare
            joined uuid;
        begin
            update household_invite i
            set used_by = bonnetje_current_user(), used_at = now()
            where i.token_hash = bonnetje_accept_invite.token_hash
              and i.used_at is null
              and i.expires_at > now()
            returning i.household_id into joined;
            if joined is null then
                raise exception 'invite_invalid';
            end if;
            insert into household_member (household_id, user_id, role)
            values (joined, bonnetje_current_user(), 'member')
            on conflict do nothing;
            return joined;
        end
        $$""",
    "bonnetje_enqueue_daily(since timestamptz)": f"""
        returns int {DEFINER} as $$
            with queued as (
                insert into sync_job (user_id)
                select a.user_id from ah_account a
                where a.status = 'ok'
                  and (a.last_sync_at is null or a.last_sync_at < $1)
                  and not exists (
                      select 1 from sync_job j
                      where j.user_id = a.user_id and j.state in ('queued', 'running')
                  )
                on conflict do nothing
                returning 1
            )
            select count(*)::int from queued
        $$""",
    "bonnetje_claim_job()": f"""
        returns table(job_id bigint, user_id uuid) {DEFINER} as $$
            update sync_job set state = 'queued', started_at = null
            where state = 'running' and started_at < now() - interval '1 hour';

            update sync_job j set state = 'running', started_at = now()
            where j.id = (
                select id from sync_job where state = 'queued'
                order by id
                for update skip locked
                limit 1
            )
            returning j.id, j.user_id;
        $$""",
    "bonnetje_finish_job(job_id bigint, error text)": f"""
        returns void {DEFINER} as $$
            update sync_job
            set state = case when $2 is null then 'done' else 'failed' end,
                error = $2,
                finished_at = now()
            where id = $1
        $$""",
}

ME = "bonnetje_current_user()"
OWN = f"user_id = {ME}"
OWNED_HOUSEHOLD = "household_id in (select bonnetje_owned_household_ids())"

# (table, policy name, command, using, with check)
POLICIES: list[tuple[str, str, str, str | None, str | None]] = [
    ("app_user", "read", "select", "id in (select bonnetje_visible_user_ids())", None),
    *[
        (table, name, command, using, check)
        for table in ("receipt", "receipt_line", "receipt_discount")
        for name, command, using, check in (
            ("read", "select", "user_id in (select bonnetje_visible_user_ids())", None),
            ("insert", "insert", None, OWN),
            ("update", "update", OWN, OWN),
            ("delete", "delete", OWN, None),
        )
        # Receipts are never deleted, so receipt gets no delete policy.
        if not (table == "receipt" and command == "delete")
    ],
    *[
        (table, "own", "all", OWN, OWN)
        for table in (
            "ah_account",
            "ah_unparsed",
            "category_group",
            "category_group_member",
            "line_override",
            "sync_job",
        )
    ],
    (
        "household",
        "read",
        "select",
        "id in (select bonnetje_my_household_ids())"
        f" or (created_by = {ME} and not bonnetje_household_has_members(id))",
        None,
    ),
    ("household", "insert", "insert", None, f"created_by = {ME}"),
    (
        "household",
        "update",
        "update",
        "id in (select bonnetje_owned_household_ids())",
        "id in (select bonnetje_owned_household_ids())",
    ),
    ("household", "delete", "delete", "id in (select bonnetje_owned_household_ids())", None),
    (
        "household_member",
        "read",
        "select",
        "household_id in (select bonnetje_my_household_ids())",
        None,
    ),
    (
        "household_member",
        "insert",
        "insert",
        None,
        f"{OWN} and role = 'owner'"
        " and not bonnetje_household_has_members(household_id)"
        " and exists (select 1 from household h"
        f" where h.id = household_id and h.created_by = {ME})",
    ),
    ("household_member", "update", "update", OWNED_HOUSEHOLD, OWNED_HOUSEHOLD),
    ("household_member", "delete", "delete", f"{OWNED_HOUSEHOLD} or {OWN}", None),
    ("household_invite", "owner", "all", OWNED_HOUSEHOLD, OWNED_HOUSEHOLD),
]

RLS_TABLES = sorted({table for table, *_ in POLICIES})

# (parent table, unique constraint on (id, user_id))
OWNER_KEYS = [("receipt", "receipt_id_user_key"), ("category_group", "category_group_id_user_key")]

# (table, column, parent table, single-column foreign key, same-owner foreign key)
SAME_OWNER_KEYS = [
    (
        "receipt_line",
        "receipt_id",
        "receipt",
        "receipt_line_receipt_id_fkey",
        "receipt_line_receipt_owner_fkey",
    ),
    (
        "receipt_discount",
        "receipt_id",
        "receipt",
        "receipt_discount_receipt_id_fkey",
        "receipt_discount_receipt_owner_fkey",
    ),
    (
        "category_group_member",
        "group_id",
        "category_group",
        "category_group_member_group_id_fkey",
        "category_group_member_group_owner_fkey",
    ),
    (
        "line_override",
        "category_group_id",
        "category_group",
        "line_override_category_group_id_fkey",
        "line_override_group_owner_fkey",
    ),
]


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    role = _app_role()
    for signature, body in FUNCTIONS.items():
        op.execute(f"create function {signature} {body}")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to {role}")

    for table in RLS_TABLES:
        op.execute(f"alter table {table} enable row level security")
    for table, name, command, using, check in POLICIES:
        sql = f"create policy {name} on {table} for {command}"
        if using is not None:
            sql += f" using ({using})"
        if check is not None:
            sql += f" with check ({check})"
        op.execute(sql)
    op.execute(f"revoke update on household_member from {role}")
    op.execute(f"grant update (role) on household_member to {role}")

    for parent, key in OWNER_KEYS:
        op.execute(f"alter table {parent} add constraint {key} unique (id, user_id)")
    for table, column, parent, single, same_owner in SAME_OWNER_KEYS:
        op.execute(f"alter table {table} drop constraint {single}")
        op.execute(
            f"alter table {table} add constraint {same_owner} foreign key ({column}, user_id)"
            f" references {parent} (id, user_id) on delete cascade"
        )

    op.execute(
        "alter default privileges in schema public"
        f" grant select, insert, update, delete on tables to {role}"
    )
    op.execute(f"alter default privileges in schema public grant usage on sequences to {role}")


def downgrade() -> None:
    role = _app_role()
    op.execute(f"alter default privileges in schema public revoke usage on sequences from {role}")
    op.execute(
        "alter default privileges in schema public"
        f" revoke select, insert, update, delete on tables from {role}"
    )
    for table, column, parent, single, same_owner in reversed(SAME_OWNER_KEYS):
        op.execute(f"alter table {table} drop constraint {same_owner}")
        op.execute(
            f"alter table {table} add constraint {single} foreign key ({column})"
            f" references {parent} (id) on delete cascade"
        )
    for parent, key in reversed(OWNER_KEYS):
        op.execute(f"alter table {parent} drop constraint {key}")
    op.execute(f"revoke update (role) on household_member from {role}")
    op.execute(f"grant update on household_member to {role}")
    for table, name, *_ in POLICIES:
        op.execute(f"drop policy {name} on {table}")
    for table in RLS_TABLES:
        op.execute(f"alter table {table} disable row level security")
    for signature in reversed(FUNCTIONS):
        op.execute(f"drop function {signature}")
