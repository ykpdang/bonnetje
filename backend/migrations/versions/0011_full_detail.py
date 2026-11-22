"""Store the product and receipt details of the product.gql.2 and receipt.gql.2 formats.

product gets the parsed prices and facts the app uses: the regular shelf price (was_cents),
the current price for everyone (now_cents), the regular price per kg or litre
(unit_price_cents, unit_price_unit "KG" or "LT"), the current offer for everyone (offer, a
JSON summary), the barcode (gtin), the Nutri-Score letter, whether it can be ordered online
(orderable, availability_label) and whether it is an AH own brand (private_label). product.raw
holds the whole product object.

product_price records the prices each time a product is fetched, so a product's price history
has points between purchases. Like the other product tables it is shared by all users and has
no row-level security, so it only holds prices that are the same for everyone.

personal_price records a member's own offers (Bonus Premium), which AH shows only to that
member, each time a product is fetched with that member's account. It has row-level security:
each user sees and writes only their own rows.

receipt gets the receipt.gql.2 details: the store type, AH's discount total, the change given,
the VAT total, and extras, a JSON summary of the VAT per rate, the payments (method and amount
only), the loyalty points earned and the number of savings stamps bought. They are null for
receipts stored in an older format.

Revision ID: 0011_full_detail
Revises: 0010_ah_device
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0011_full_detail"
down_revision: str | None = "0010_ah_device"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
PRODUCT_COLUMNS = [
    ("was_cents", sa.BigInteger),
    ("now_cents", sa.BigInteger),
    ("unit_price_cents", sa.BigInteger),
    ("unit_price_unit", sa.Text),
    ("offer", JSONB),
    ("gtin", sa.Text),
    ("nutri_score", sa.Text),
    ("orderable", sa.Boolean),
    ("availability_label", sa.Text),
    ("private_label", sa.Boolean),
]
RECEIPT_COLUMNS = [
    ("store_type", sa.Text),
    ("ah_discount_total_cents", sa.BigInteger),
    ("change_cents", sa.BigInteger),
    ("vat_cents", sa.BigInteger),
    ("extras", JSONB),
]
OWN = "user_id = bonnetje_current_user()"


def _product_fk() -> sa.Column:
    return sa.Column(
        "webshop_id",
        sa.BigInteger,
        sa.ForeignKey("product.webshop_id", ondelete="cascade"),
        nullable=False,
    )


def upgrade() -> None:
    for name, kind in PRODUCT_COLUMNS:
        op.add_column("product", sa.Column(name, kind))
    for name, kind in RECEIPT_COLUMNS:
        op.add_column("receipt", sa.Column(name, kind))
    op.create_table(
        "product_price",
        _product_fk(),
        sa.Column("observed_at", TZ, nullable=False),
        sa.Column("was_cents", sa.BigInteger),
        sa.Column("now_cents", sa.BigInteger),
        sa.Column("unit_price_cents", sa.BigInteger),
        sa.Column("unit_price_unit", sa.Text),
        sa.Column("offer", JSONB),
        sa.PrimaryKeyConstraint("webshop_id", "observed_at"),
    )
    op.create_table(
        "personal_price",
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("app_user.id", ondelete="cascade"),
            nullable=False,
        ),
        _product_fk(),
        sa.Column("observed_at", TZ, nullable=False),
        sa.Column("now_cents", sa.BigInteger),
        sa.Column("offer", JSONB),
        sa.Column("raw", JSONB),
        sa.PrimaryKeyConstraint("user_id", "webshop_id", "observed_at"),
    )
    op.create_index("personal_price_product", "personal_price", ["webshop_id"])
    op.execute("alter table personal_price enable row level security")
    op.execute(f"create policy own on personal_price for all using ({OWN}) with check ({OWN})")


def downgrade() -> None:
    op.drop_table("personal_price")
    op.drop_table("product_price")
    for name, _ in reversed(RECEIPT_COLUMNS):
        op.drop_column("receipt", name)
    for name, _ in reversed(PRODUCT_COLUMNS):
        op.drop_column("product", name)
