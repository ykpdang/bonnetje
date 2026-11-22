"""AH's product range, crawled from its product search, and the state of the crawl.

catalogue_product holds every product the crawl found, with data that is the same for every
member: shelf_cents is the regular shelf price of one sales unit and unit_price_cents the
regular price per unit_price_unit ("kg" or "l"); offers and personal prices are not stored.
taxonomy_id is the product's lowest AH category. last_seen_at is when a crawl last found the
product; gone_at is set when two finished crawls in a row did not find it, and cleared when
one finds it again.

catalogue_crawl has a row per crawl. todo lists the AH categories still to crawl, the first
being the one in progress, and next_page is its next result page. At most one crawl is open
(finished_at null). last_run_at is when a slice of it last ran and last_error why the last
slice stopped early.

Both tables are shared by all users and have no row-level security: they hold AH's catalogue
data only.

bonnetje_catalogue_accounts lists the users with a usable AH account, oldest user first, so
the crawl can borrow the account of the instance's first user. Like the other definer functions
it returns ids only, pins search_path, and only the app role may execute it.

Revision ID: 0016_catalogue
Revises: 0015_category_estimate
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0016_catalogue"
down_revision: str | None = "0015_category_estimate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)

SIGNATURE = "bonnetje_catalogue_accounts()"
BODY = """
    returns setof uuid stable language sql security definer
    set search_path = public, pg_temp as $$
        select u.id from app_user u join ah_account a on a.user_id = u.id
        where a.status = 'ok'
        order by u.created_at, u.id
    $$
"""


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    op.create_table(
        "catalogue_product",
        sa.Column("webshop_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("hq_id", sa.BigInteger),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("brand", sa.Text),
        sa.Column("sales_unit_size", sa.Text),
        sa.Column("shelf_cents", sa.BigInteger),
        sa.Column("unit_price_cents", sa.BigInteger),
        sa.Column("unit_price_unit", sa.Text),
        sa.Column("nutri_score", sa.Text),
        sa.Column("taxonomy_id", sa.BigInteger, sa.ForeignKey("taxonomy.id")),
        sa.Column("image_url", sa.Text),
        sa.Column("orderable", sa.Boolean),
        sa.Column("availability_label", sa.Text),
        sa.Column("first_seen_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", TZ, nullable=False),
        sa.Column("gone_at", TZ),
        sa.CheckConstraint(
            "unit_price_unit in ('kg', 'l')", name="catalogue_product_unit_price_unit"
        ),
        sa.CheckConstraint(
            "nutri_score in ('A', 'B', 'C', 'D', 'E')", name="catalogue_product_nutri_score"
        ),
    )
    op.create_index("catalogue_product_taxonomy", "catalogue_product", ["taxonomy_id"])
    op.create_index("catalogue_product_hq", "catalogue_product", ["hq_id"])
    op.create_table(
        "catalogue_crawl",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("finished_at", TZ),
        sa.Column("todo", JSONB, nullable=False),
        sa.Column("next_page", sa.Integer, nullable=False, server_default="0"),
        sa.Column("requests", sa.Integer, nullable=False, server_default="0"),
        sa.Column("products", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_run_at", TZ),
        sa.Column("last_error", sa.Text),
    )
    op.create_index(
        "catalogue_crawl_one_open",
        "catalogue_crawl",
        [sa.text("(finished_at is null)")],
        unique=True,
        postgresql_where=sa.text("finished_at is null"),
    )
    op.execute(f"create function {SIGNATURE} {BODY}")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to {_app_role()}")


def downgrade() -> None:
    op.execute(f"drop function {SIGNATURE}")
    op.drop_table("catalogue_crawl")
    op.drop_table("catalogue_product")
