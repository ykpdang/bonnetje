"""Record the translator revision on quarantined rows.

Revision ID: 0003_unparsed_parsed_with
Revises: 0002_rls
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_unparsed_parsed_with"
down_revision: str | None = "0002_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ah_unparsed", sa.Column("parsed_with", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("ah_unparsed", "parsed_with")
