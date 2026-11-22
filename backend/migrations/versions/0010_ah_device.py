"""Give each AH account its own device profile.

device_model (an iPhone hardware identifier) and device_ios (an iOS version like 26.1) are the
device the account presents itself as to AH. Both are null until one is assigned, which the app
does on the account's next request. ah_account keeps its row-level security and privileges.

Revision ID: 0010_ah_device
Revises: 0009_product_size
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_ah_device"
down_revision: str | None = "0009_product_size"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ah_account", sa.Column("device_model", sa.Text))
    op.add_column("ah_account", sa.Column("device_ios", sa.Text))
    op.create_check_constraint(
        "ah_account_device_both_or_none",
        "ah_account",
        "(device_model is null) = (device_ios is null)",
    )


def downgrade() -> None:
    op.drop_constraint("ah_account_device_both_or_none", "ah_account")
    op.drop_column("ah_account", "device_ios")
    op.drop_column("ah_account", "device_model")
