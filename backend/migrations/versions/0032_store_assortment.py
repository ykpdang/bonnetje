"""The store each user shops at, and which products AH's stores carry.

ah_store holds AH stores as AH lists them: the stores a store search found and the stores
users chose. It is shared like the catalogue and holds no user data.

user_store holds one row per user who chose "my store". It has row-level security: each user
sees and changes only their own row.

store_assortment caches, per store and product, whether the store carries the product
(status IN_ASSORTMENT or NOT_IN_ASSORTMENT; null when AH did not say), and when that was last
checked. It is shared like the catalogue and holds no user data.

bonnetje_chosen_stores lists the stores at least one user chose, and bonnetje_store_bought the
products bought by the users who chose a store, so the worker knows what to check first. Like
the other definer functions they return ids only, pin search_path, and only the app role may
execute them.

Revision ID: 0032_store_assortment
Revises: 0030_hidden_alternatives
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0032_store_assortment"
down_revision: str | None = "0031_overview_layout"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"

FUNCTIONS = {
    "bonnetje_chosen_stores()": """
        returns setof bigint stable language sql security definer
        set search_path = public, pg_temp as $$
            select distinct store_id from user_store order by store_id
        $$
    """,
    "bonnetje_store_bought(p_store bigint)": """
        returns setof bigint stable language sql security definer
        set search_path = public, pg_temp as $$
            select distinct h.webshop_id
            from user_store s
            join receipt_line l on l.user_id = s.user_id
            join hq_product h on h.hq_id = l.hq_id
            where s.store_id = p_store and h.webshop_id is not null
        $$
    """,
}


def _app_role() -> str:
    role = os.environ.get("BONNETJE_DB_APP_ROLE", "bonnetje_app")
    return op.get_bind().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    op.execute(
        """
        create table ah_store (
            id bigint primary key,
            name text,
            store_type text,
            street text,
            house_number text,
            house_number_extra text,
            postal_code text,
            city text,
            fetched_at timestamptz not null
        )
        """
    )
    op.execute(
        """
        create table user_store (
            user_id uuid primary key references app_user (id) on delete cascade,
            store_id bigint not null references ah_store (id),
            chosen_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index user_store_store on user_store (store_id)")
    op.execute("alter table user_store enable row level security")
    op.execute(f"create policy own on user_store for all using ({OWN}) with check ({OWN})")
    op.execute(
        """
        create table store_assortment (
            store_id bigint not null references ah_store (id) on delete cascade,
            webshop_id bigint not null,
            status text,
            checked_at timestamptz not null,
            primary key (store_id, webshop_id),
            constraint store_assortment_status
                check (status in ('IN_ASSORTMENT', 'NOT_IN_ASSORTMENT'))
        )
        """
    )
    role = _app_role()
    for signature, body in FUNCTIONS.items():
        op.execute(f"create function {signature} {body}")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to {role}")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"drop function {signature}")
    op.execute("drop table store_assortment")
    op.execute("drop table user_store")
    op.execute("drop table ah_store")
