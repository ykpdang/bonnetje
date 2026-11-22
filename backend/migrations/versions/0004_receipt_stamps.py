"""Store what a receipt paid for savings stamps.

Revision ID: 0004_receipt_stamps
Revises: 0003_unparsed_parsed_with
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_receipt_stamps"
down_revision: str | None = "0003_unparsed_parsed_with"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "receipt",
        sa.Column("stamps_cents", sa.BigInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("receipt", "stamps_cents")
