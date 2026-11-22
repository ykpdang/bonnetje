"""Record per user when each product was last fetched with that user's account.

personal_check holds one row per user and product: the time of the user's latest fetch of the
product. The daily staples refresh uses it to decide, for each user separately, which staples
are due, because a fetch by another household member does not show this user's own offers.
Like personal_price it has row-level security: each user sees and writes only their own rows.

Revision ID: 0024_staple_offers
Revises: 0023_catalogue_anonymous
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0024_staple_offers"
down_revision: str | None = "0023_catalogue_anonymous"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"


def upgrade() -> None:
    op.create_table(
        "personal_check",
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("app_user.id", ondelete="cascade"),
            nullable=False,
        ),
        sa.Column(
            "webshop_id",
            sa.BigInteger,
            sa.ForeignKey("product.webshop_id", ondelete="cascade"),
            nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "webshop_id"),
    )
    op.create_index("personal_check_product", "personal_check", ["webshop_id"])
    op.execute("alter table personal_check enable row level security")
    op.execute(f"create policy own on personal_check for all using ({OWN}) with check ({OWN})")


def downgrade() -> None:
    op.drop_table("personal_check")
