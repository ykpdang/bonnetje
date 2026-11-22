"""Receipt lines and receipts built in memory for the insight tests."""

from datetime import UTC, date, datetime, time
from uuid import UUID

from bonnetje.api import schemas

USER = UUID("00000000-0000-0000-0000-0000000000aa")
GROCERIES = schemas.LineGroup(key="ah:1", kind="ah", name="Groceries", color=None, rest=False)

_ids = iter(range(1, 10**9))


def at(day: date, hour: int = 11) -> datetime:
    """Return a time on an Amsterdam day, in UTC (Amsterdam is UTC+1 or +2, so hour 11 is safe)."""
    return datetime.combine(day, time(hour), UTC)


def line(
    day: date,
    webshop_id: int | None,
    amount: int,
    *,
    quantity: float = 1,
    size: str | None = "1 stuk",
    net: int | None = None,
    deposit: int = 0,
    receipt_id: int = 1,
    group: schemas.LineGroup = GROCERIES,
    title: str | None = None,
    hour: int = 11,
) -> schemas.Line:
    """Return a counted line; amount is for all items, so the shelf price is amount / quantity."""
    return schemas.Line(
        id=next(_ids),
        receipt_id=receipt_id,
        user_id=USER,
        purchased_at=at(day, hour),
        hq_id=webshop_id or 0,
        webshop_id=webshop_id,
        name=f"LINE {webshop_id}",
        title=title if title is not None else (f"Product {webshop_id}" if webshop_id else None),
        image_url=None,
        quantity=quantity,
        weight_amount=None,
        weight_unit=None,
        unit_price_cents=None,
        amount_cents=amount,
        sales_unit_size=size,
        discount_share_cents=(net - amount) if net is not None else 0,
        net_cents=net if net is not None else amount,
        deposit_cents=deposit,
        discount_flag=None,
        category_path=[schemas.CategoryNode(id=1, name="Groceries")],
        group=group,
        drill_path=[],
    )


def receipt(
    day: date,
    total: int,
    *,
    receipt_id: int | None = None,
    discount: int = 0,
    stamps: int = 0,
    hour: int = 11,
) -> schemas.Receipt:
    """Return a receipt of USER."""
    return schemas.Receipt(
        id=receipt_id if receipt_id is not None else next(_ids),
        user_id=USER,
        purchased_at=at(day, hour),
        store="AH Test",
        total_cents=total,
        discount_total_cents=discount,
        stamps_cents=stamps,
        line_count=1,
    )
