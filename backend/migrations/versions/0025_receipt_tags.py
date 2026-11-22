"""Tags on receipts, and receipts excluded from statistics.

receipt.excluded marks a receipt that the statistics leave out; it still shows in the
receipts list and the CSV export. receipt_tag holds free-text tags, several per receipt. A
tag is trimmed, 1 to 40 characters, and appears once per receipt regardless of case.

Both belong to the receipt's owner. The existing receipt policies already let only the owner
update a receipt, so only they can exclude it. receipt_tag follows the policies of
receipt_line: household members read each other's tags, and only the owner adds or removes
them. Its (receipt_id, user_id) key points at a receipt with the same owner.

Revision ID: 0025_receipt_tags
Revises: 0024_staple_offers
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025_receipt_tags"
down_revision: str | None = "0024_staple_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "user_id = bonnetje_current_user()"

# (policy name, command, using, with check)
POLICIES: list[tuple[str, str, str | None, str | None]] = [
    ("read", "select", "user_id in (select bonnetje_visible_user_ids())", None),
    ("insert", "insert", None, OWN),
    ("update", "update", OWN, OWN),
    ("delete", "delete", OWN, None),
]


def upgrade() -> None:
    op.execute("alter table receipt add column excluded boolean not null default false")
    op.execute(
        """
        create table receipt_tag (
            receipt_id bigint not null,
            user_id uuid not null references app_user (id) on delete cascade,
            tag text not null,
            primary key (receipt_id, tag),
            constraint receipt_tag_shape
                check (tag = btrim(tag) and char_length(tag) between 1 and 40),
            constraint receipt_tag_receipt_owner_fkey foreign key (receipt_id, user_id)
                references receipt (id, user_id) on delete cascade
        )
        """
    )
    op.execute("create unique index receipt_tag_once on receipt_tag (receipt_id, lower(tag))")
    op.execute("create index receipt_tag_user on receipt_tag (user_id, tag)")
    op.execute("alter table receipt_tag enable row level security")
    for name, command, using, check in POLICIES:
        sql = f"create policy {name} on receipt_tag for {command}"
        if using is not None:
            sql += f" using ({using})"
        if check is not None:
            sql += f" with check ({check})"
        op.execute(sql)


def downgrade() -> None:
    op.execute("drop table receipt_tag")
    op.execute("alter table receipt drop column excluded")
