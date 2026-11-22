"""Initial schema.

Revision ID: 0001_initial
Revises:
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID
TZ = sa.DateTime(timezone=True)
NEW_UUID = sa.text("gen_random_uuid()")
NOW = sa.text("now()")


def _user_fk() -> sa.Column:
    return sa.Column(
        "user_id", UUID, sa.ForeignKey("app_user.id", ondelete="cascade"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("id", UUID, primary_key=True, server_default=NEW_UUID),
        sa.Column("oidc_issuer", sa.Text, nullable=False),
        sa.Column("oidc_subject", sa.Text, nullable=False),
        sa.Column("email", sa.Text),
        sa.Column("display_name", sa.Text),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.UniqueConstraint("oidc_issuer", "oidc_subject"),
    )
    op.create_table(
        "web_session",
        sa.Column("token_hash", sa.Text, primary_key=True),
        _user_fk(),
        sa.Column("expires_at", TZ, nullable=False),
    )
    op.create_table(
        "ah_account",
        sa.Column(
            "user_id", UUID, sa.ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
        ),
        sa.Column("access_token_enc", sa.Text, nullable=False),
        sa.Column("refresh_token_enc", sa.Text, nullable=False),
        sa.Column("access_expires_at", TZ),
        sa.Column("member_id", sa.Text),
        sa.Column("status", sa.Text, nullable=False, server_default="ok"),
        sa.Column("last_sync_at", TZ),
        sa.Column("last_sync_error", sa.Text),
        sa.Column("last_sync_warning", sa.Text),
        sa.CheckConstraint("status in ('ok','needs_relink')"),
    )
    op.create_table(
        "receipt",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        _user_fk(),
        sa.Column("ah_receipt_id", sa.Text, nullable=False),
        sa.Column("purchased_at", TZ, nullable=False),
        sa.Column("total_cents", sa.BigInteger, nullable=False),
        sa.Column("discount_total_cents", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("store", sa.Text),
        sa.Column("raw", pg.JSONB),
        sa.Column("ah_format", sa.Text),
        sa.Column("parsed_with", sa.Text),
        sa.Column("reconcile_diff_cents", sa.BigInteger, nullable=False, server_default="0"),
        sa.UniqueConstraint("user_id", "ah_receipt_id"),
    )
    op.create_table(
        "ah_unparsed",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        _user_fk(),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("ah_id", sa.Text, nullable=False),
        sa.Column("ah_format", sa.Text),
        sa.Column("raw", pg.JSONB),
        sa.Column("error", sa.Text),
        sa.Column("field_path", sa.Text),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.Column("resolved_at", TZ),
        sa.CheckConstraint("kind in ('receipt','product')"),
    )
    op.create_table(
        "receipt_line",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "receipt_id",
            sa.BigInteger,
            sa.ForeignKey("receipt.id", ondelete="cascade"),
            nullable=False,
        ),
        _user_fk(),
        sa.Column("line_no", sa.Integer, nullable=False),
        sa.Column("hq_id", sa.BigInteger),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("quantity", sa.Double, nullable=False),
        sa.Column("weight_amount", sa.Double),
        sa.Column("weight_unit", sa.Text),
        sa.Column("unit_price_cents", sa.BigInteger),
        sa.Column("amount_cents", sa.BigInteger, nullable=False),
        sa.Column("deposit_cents", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("discount_flag", sa.Text),
        sa.Column("discount_share_cents", sa.BigInteger, nullable=False, server_default="0"),
    )
    op.create_index("receipt_line_user_hq", "receipt_line", ["user_id", "hq_id"])
    op.create_index("receipt_line_receipt", "receipt_line", ["receipt_id"])
    op.create_table(
        "receipt_discount",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "receipt_id",
            sa.BigInteger,
            sa.ForeignKey("receipt.id", ondelete="cascade"),
            nullable=False,
        ),
        _user_fk(),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "category_group",
        sa.Column("id", UUID, primary_key=True, server_default=NEW_UUID),
        _user_fk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("color", sa.Text),
    )
    op.create_table(
        "category_group_member",
        sa.Column(
            "group_id", UUID, sa.ForeignKey("category_group.id", ondelete="cascade"), nullable=False
        ),
        _user_fk(),
        sa.Column("taxonomy_id", sa.BigInteger, nullable=False),
        sa.PrimaryKeyConstraint("group_id", "taxonomy_id"),
        sa.UniqueConstraint("user_id", "taxonomy_id"),
    )
    op.create_table(
        "line_override",
        sa.Column(
            "user_id", UUID, sa.ForeignKey("app_user.id", ondelete="cascade"), nullable=False
        ),
        sa.Column("hq_id", sa.BigInteger, nullable=False),
        sa.Column(
            "category_group_id", UUID, sa.ForeignKey("category_group.id", ondelete="cascade")
        ),
        sa.Column("taxonomy_id", sa.BigInteger),
        sa.PrimaryKeyConstraint("user_id", "hq_id"),
        sa.CheckConstraint(
            "(category_group_id is not null) <> (taxonomy_id is not null)",
            name="line_override_one_target",
        ),
    )
    op.create_table(
        "household",
        sa.Column("id", UUID, primary_key=True, server_default=NEW_UUID),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("created_by", UUID, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
    )
    op.create_table(
        "household_member",
        sa.Column(
            "household_id", UUID, sa.ForeignKey("household.id", ondelete="cascade"), nullable=False
        ),
        sa.Column(
            "user_id", UUID, sa.ForeignKey("app_user.id", ondelete="cascade"), nullable=False
        ),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("joined_at", TZ, nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("household_id", "user_id"),
        sa.CheckConstraint("role in ('owner','member')"),
    )
    op.create_table(
        "household_invite",
        sa.Column("token_hash", sa.Text, primary_key=True),
        sa.Column(
            "household_id", UUID, sa.ForeignKey("household.id", ondelete="cascade"), nullable=False
        ),
        sa.Column("created_by", UUID, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("used_by", UUID, sa.ForeignKey("app_user.id")),
        sa.Column("used_at", TZ),
    )
    op.create_table(
        "sync_job",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        _user_fk(),
        sa.Column("state", sa.Text, nullable=False, server_default="queued"),
        sa.Column("done", sa.Integer, nullable=False, server_default="0"),
        sa.Column("total", sa.Integer),
        sa.Column("error", sa.Text),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.Column("started_at", TZ),
        sa.Column("finished_at", TZ),
        sa.CheckConstraint("state in ('queued','running','done','failed')"),
    )
    op.create_index(
        "sync_job_one_active",
        "sync_job",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("state in ('queued','running')"),
    )
    op.create_table(
        "product",
        sa.Column("webshop_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("hq_id", sa.BigInteger, unique=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("brand", sa.Text),
        sa.Column("sales_unit_size", sa.Text),
        sa.Column("image_url", sa.Text),
        sa.Column("fetched_at", TZ, nullable=False, server_default=NOW),
        sa.Column("raw", pg.JSONB),
        sa.Column("ah_format", sa.Text),
        sa.Column("parsed_with", sa.Text),
    )
    op.create_table(
        "taxonomy",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("parent_id", sa.BigInteger),
    )
    op.create_table(
        "product_taxonomy",
        sa.Column(
            "webshop_id",
            sa.BigInteger,
            sa.ForeignKey("product.webshop_id", ondelete="cascade"),
            primary_key=True,
        ),
        sa.Column("taxonomy_id", sa.BigInteger, sa.ForeignKey("taxonomy.id"), nullable=False),
    )
    op.create_table(
        "hq_product",
        sa.Column("hq_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("webshop_id", sa.BigInteger),
        sa.Column("resolved_at", TZ),
    )

    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    quoted = op.get_bind().dialect.identifier_preparer.quote(role)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {quoted}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {quoted}")


def downgrade() -> None:
    for table in (
        "hq_product",
        "product_taxonomy",
        "taxonomy",
        "product",
        "sync_job",
        "household_invite",
        "household_member",
        "household",
        "line_override",
        "category_group_member",
        "category_group",
        "receipt_discount",
        "receipt_line",
        "ah_unparsed",
        "receipt",
        "ah_account",
        "web_session",
        "app_user",
    ):
        op.drop_table(table)
