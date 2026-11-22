"""Hidden alternative suggestions per user, and AH's similar products per product.

hidden_alternative holds one row per user and pair of products: the user hid the suggestion
of alternative_webshop_id for webshop_id. It has row-level security: each user sees and
changes only their own rows. The ids are not foreign keys, since either product may be known
only from the catalogue.

ah_similar caches AH's similar products (productAlternatives) for the products whose
alternatives depend on them. It is shared like the catalogue. wanted_at is when the
alternatives last needed the list, fetched_at when it was last read from AH (null before the
first time), and similar_ids the list, most similar first.

Revision ID: 0030_hidden_alternatives
Revises: 0029_skip_disabled
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030_hidden_alternatives"
down_revision: str | None = "0029_skip_disabled"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"


def upgrade() -> None:
    op.execute(
        """
        create table hidden_alternative (
            user_id uuid not null references app_user (id) on delete cascade,
            webshop_id bigint not null,
            alternative_webshop_id bigint not null,
            hidden_at timestamptz not null default now(),
            primary key (user_id, webshop_id, alternative_webshop_id),
            constraint hidden_alternative_other check (webshop_id <> alternative_webshop_id)
        )
        """
    )
    op.execute("alter table hidden_alternative enable row level security")
    op.execute(f"create policy own on hidden_alternative for all using ({OWN}) with check ({OWN})")
    op.execute(
        """
        create table ah_similar (
            webshop_id bigint primary key,
            similar_ids bigint[],
            wanted_at timestamptz not null,
            fetched_at timestamptz
        )
        """
    )
    op.execute("create index ah_similar_due on ah_similar (fetched_at nulls first)")


def downgrade() -> None:
    op.execute("drop table ah_similar")
    op.execute("drop table hidden_alternative")
