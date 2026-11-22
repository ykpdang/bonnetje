"""Each user's own overview: which widgets it shows, in which order.

overview_layout holds at most one row per user. layout is a JSON object with a version and
the widgets in order, each with its id and whether it is shown. It has row-level security:
each user sees and changes only their own row, also within a household.

Revision ID: 0031_overview_layout
Revises: 0030_hidden_alternatives
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0031_overview_layout"
down_revision: str | None = "0030_hidden_alternatives"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"


def upgrade() -> None:
    op.execute(
        """
        create table overview_layout (
            user_id uuid primary key references app_user (id) on delete cascade,
            layout jsonb not null,
            updated_at timestamptz not null default now(),
            constraint overview_layout_object check (jsonb_typeof(layout) = 'object')
        )
        """
    )
    op.execute("alter table overview_layout enable row level security")
    op.execute(f"create policy own on overview_layout for all using ({OWN}) with check ({OWN})")


def downgrade() -> None:
    op.execute("drop table overview_layout")
