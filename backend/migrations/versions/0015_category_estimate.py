"""Estimated categories for products without one, and suggestions for unknown receipt lines.

AH gives no category for products it no longer sells. product_estimate holds the category of
a similar product found with AH's product search: taxonomy_id is the estimated category,
source_webshop_id and source_title the product it was taken from and score how similar its
title is (0 to 1). A row without taxonomy_id records a search that found no similar product.
searched_at is when AH was last searched for the product. When the search found no product
similar enough for an estimate, the suggested_ columns may hold a looser match the same way;
it is only offered to the user as a choice.

hq_suggestion does the same for receipt products that AH cannot resolve to a webshop
product, searched by their receipt text. It is only offered to the user as a choice and never
counts as the line's category.

Like the other product tables both are shared by all users and have no row-level security:
they hold AH's catalogue data only.

Revision ID: 0015_category_estimate
Revises: 0014_budget
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_category_estimate"
down_revision: str | None = "0014_budget"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def _found_columns() -> list[sa.Column]:
    return [
        sa.Column("searched_at", TZ, nullable=False),
        sa.Column("taxonomy_id", sa.BigInteger, sa.ForeignKey("taxonomy.id")),
        sa.Column("source_webshop_id", sa.BigInteger),
        sa.Column("source_title", sa.Text),
        sa.Column("score", sa.Double),
    ]


def upgrade() -> None:
    op.create_table(
        "product_estimate",
        sa.Column(
            "webshop_id",
            sa.BigInteger,
            sa.ForeignKey("product.webshop_id", ondelete="cascade"),
            primary_key=True,
        ),
        *_found_columns(),
        sa.Column("suggested_taxonomy_id", sa.BigInteger, sa.ForeignKey("taxonomy.id")),
        sa.Column("suggested_webshop_id", sa.BigInteger),
        sa.Column("suggested_title", sa.Text),
        sa.Column("suggested_score", sa.Double),
    )
    op.create_table(
        "hq_suggestion",
        sa.Column("hq_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("query", sa.Text, nullable=False),
        *_found_columns(),
    )


def downgrade() -> None:
    op.drop_table("hq_suggestion")
    op.drop_table("product_estimate")
