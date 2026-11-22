"""Instance settings saved on the Admin page.

instance_setting gets one nullable column per setting that can be changed on the Admin page:
sync_hour, notifications_enabled, notifications_allow_private, notifications_max_targets,
catalogue_enabled, catalogue_interval_days, catalogue_requests_per_day,
similar_requests_per_day, assortment_requests_per_day, session_days and auth_local. Null
means the value was not saved, so the env variable or the built-in default applies. Check
constraints hold the same ranges as the env settings.

The app role may read these columns. Only bonnetje_admin_set_app_settings changes them: it
checks that the current user is an enabled admin and then sets all of them, pins search_path,
and only the app role may execute it.

Revision ID: 0033_app_settings
Revises: 0032_store_assortment
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_app_settings"
down_revision: str | None = "0032_store_assortment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFINER_PLPGSQL = "language plpgsql security definer set search_path = public, pg_temp"

# Each column, its type and its range check (None for booleans).
COLUMNS: dict[str, tuple[type[sa.Integer] | type[sa.Boolean], str | None]] = {
    "sync_hour": (sa.Integer, "sync_hour between 0 and 23"),
    "notifications_enabled": (sa.Boolean, None),
    "notifications_allow_private": (sa.Boolean, None),
    "notifications_max_targets": (sa.Integer, "notifications_max_targets >= 0"),
    "catalogue_enabled": (sa.Boolean, None),
    "catalogue_interval_days": (sa.Integer, "catalogue_interval_days >= 1"),
    "catalogue_requests_per_day": (sa.Integer, "catalogue_requests_per_day between 1 and 1000"),
    "similar_requests_per_day": (sa.Integer, "similar_requests_per_day between 1 and 500"),
    "assortment_requests_per_day": (
        sa.Integer,
        "assortment_requests_per_day between 0 and 2000",
    ),
    "session_days": (sa.Integer, "session_days between 1 and 365"),
    "auth_local": (sa.Boolean, None),
}

SIGNATURE = (
    "bonnetje_admin_set_app_settings(p_sync_hour int, p_notifications_enabled boolean,"
    " p_notifications_allow_private boolean, p_notifications_max_targets int,"
    " p_catalogue_enabled boolean, p_catalogue_interval_days int,"
    " p_catalogue_requests_per_day int, p_similar_requests_per_day int,"
    " p_assortment_requests_per_day int, p_session_days int, p_auth_local boolean)"
)

BODY = f"""
    returns void {DEFINER_PLPGSQL} as $$
    begin
        perform bonnetje_require_admin();
        update instance_setting set
            sync_hour = p_sync_hour,
            notifications_enabled = p_notifications_enabled,
            notifications_allow_private = p_notifications_allow_private,
            notifications_max_targets = p_notifications_max_targets,
            catalogue_enabled = p_catalogue_enabled,
            catalogue_interval_days = p_catalogue_interval_days,
            catalogue_requests_per_day = p_catalogue_requests_per_day,
            similar_requests_per_day = p_similar_requests_per_day,
            assortment_requests_per_day = p_assortment_requests_per_day,
            session_days = p_session_days,
            auth_local = p_auth_local;
    end
    $$"""


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    role = _app_role()
    for name, (kind, check) in COLUMNS.items():
        op.add_column("instance_setting", sa.Column(name, kind))
        if check is not None:
            op.create_check_constraint(f"instance_setting_{name}", "instance_setting", check)
    op.execute(f"grant select ({', '.join(COLUMNS)}) on instance_setting to {role}")
    op.execute(f"create function {SIGNATURE} {BODY}")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to {role}")


def downgrade() -> None:
    op.execute(f"drop function {SIGNATURE}")
    for name in reversed(COLUMNS):
        op.drop_column("instance_setting", name)
