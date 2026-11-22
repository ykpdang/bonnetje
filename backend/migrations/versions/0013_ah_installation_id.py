"""Give each AH account an app installation id.

installation_id is the value the Android app sends as x-fraud-detection-installation-id. It
is assigned when the account is linked, or on first use for an existing account, and stays
until the account is linked again.

Revision ID: 0013_ah_installation_id
Revises: 0012_ah_platform
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_ah_installation_id"
down_revision: str | None = "0012_ah_platform"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ah_account", sa.Column("installation_id", sa.Text))


def downgrade() -> None:
    op.drop_column("ah_account", "installation_id")
