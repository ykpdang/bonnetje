"""Link each AH account as an iPhone or an Android phone.

platform is ios or android: the Albert Heijn app the account presents itself as, which also
decides the client id its tokens are bound to. Existing accounts were linked as iPhones, so
they get ios. device_ios becomes device_os, since it holds the Android version for an
Android account. ah_account keeps its row-level security and privileges.

Downgrading leaves Android accounts without a device profile and marks them needs_relink,
because their tokens only work with the Android client id.

Revision ID: 0012_ah_platform
Revises: 0011_full_detail
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_ah_platform"
down_revision: str | None = "0011_full_detail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ah_account", sa.Column("platform", sa.Text, nullable=False, server_default="ios")
    )
    op.create_check_constraint(
        "ah_account_platform", "ah_account", "platform in ('ios', 'android')"
    )
    op.alter_column("ah_account", "device_ios", new_column_name="device_os")


def downgrade() -> None:
    op.execute(
        "update ah_account set device_model = null, device_os = null, status = 'needs_relink'"
        " where platform = 'android'"
    )
    op.alter_column("ah_account", "device_os", new_column_name="device_ios")
    op.drop_constraint("ah_account_platform", "ah_account")
    op.drop_column("ah_account", "platform")
