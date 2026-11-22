"""Keep the history of each product's sales unit size.

AH reports only a product's current size, and product.sales_unit_size holds the latest one.
product_size holds each size with the time it was valid: from valid_from up to valid_to, or
until now when valid_to is null. A product has at most one open row. Its first row starts at
'-infinity', because purchases before the first fetch can only be given the first size known.

Upgrading gives every product that has a size one open row from '-infinity'. Like the other
product tables, product_size is shared by all users and has no row-level security; the app
role gets its privileges from the schema's default privileges.

Revision ID: 0009_product_size
Revises: 0008_claim_orphans
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_product_size"
down_revision: str | None = "0008_claim_orphans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "product_size",
        sa.Column(
            "webshop_id",
            sa.BigInteger,
            sa.ForeignKey("product.webshop_id", ondelete="cascade"),
            nullable=False,
        ),
        sa.Column("sales_unit_size", sa.Text, nullable=False),
        sa.Column("valid_from", TZ, nullable=False),
        sa.Column("valid_to", TZ),
        sa.PrimaryKeyConstraint("webshop_id", "valid_from"),
        sa.CheckConstraint("valid_to > valid_from", name="product_size_valid_range"),
    )
    op.create_index(
        "product_size_one_open",
        "product_size",
        ["webshop_id"],
        unique=True,
        postgresql_where=sa.text("valid_to is null"),
    )
    op.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
        " select webshop_id, sales_unit_size, '-infinity' from product"
        " where sales_unit_size is not null"
    )


def downgrade() -> None:
    op.drop_table("product_size")
