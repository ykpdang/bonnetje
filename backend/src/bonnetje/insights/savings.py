"""What Bonus, Bonus Box, Premium and other discounts saved in a period.

AH lists a receipt's discounts with a type and a short name. classify_discount sorts them
into kinds:

- BONUS is product Bonus (lines flagged B), except that a BONUS discount whose name holds
  PREMIUM ("BIO PREMIUM", "TERRAPREMIUM") is a Premium discount. A PREMIUM or PERSONAL type
  is one too.
- BBOX is Bonus Box (lines flagged BB), the member's chosen personal offers.
- A type of only digits is a discount on the whole receipt, such as "200" for Mijn AH Miles.
- Anything else is other: scratch card prizes (KRAS), price stickers ("35% K") and types
  not seen before.

Top products are ranked by their share of the product discounts (types BONUS and BBOX),
spread over the receipt's lines the way the sync spreads them (see
bonnetje.sync.discounts). Other discounts are not tied to a product and are left out there.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.parse import ParsedDiscount, ParsedLine
from bonnetje.api import schemas
from bonnetje.api.schemas import DiscountKind
from bonnetje.db.models import HqProduct, Product, Receipt, ReceiptDiscount, ReceiptLine
from bonnetje.lines import counted
from bonnetje.periods import amsterdam_range
from bonnetje.sync.discounts import allocate_discounts

KINDS: tuple[DiscountKind, ...] = ("bonus", "bonus_box", "premium", "receipt", "other")
PREMIUM_TYPES = frozenset({"PREMIUM", "PERSONAL"})
PREMIUM_MARKER = "PREMIUM"
# The discount types tied to flagged lines, which top products are ranked by.
PRODUCT_TYPES = frozenset({"BONUS", "BBOX"})
TOP_PRODUCTS = 10


def classify_discount(kind: str, name: str) -> DiscountKind:
    """Return the kind of a receipt discount.

    :param kind: The discount's type as AH sent it, such as "BONUS" or "BBOX".
    :param name: The discount's name, such as "BIO PREMIUM".
    :return: "bonus", "bonus_box", "premium", "receipt" or "other".
    """
    code = kind.strip().upper()
    if code == "BBOX":
        return "bonus_box"
    if code in PREMIUM_TYPES or (code == "BONUS" and PREMIUM_MARKER in name.upper()):
        return "premium"
    if code == "BONUS":
        return "bonus"
    if code.isdigit():
        return "receipt"
    return "other"


def previous_year(start: date, end: date) -> tuple[date, date]:
    """Return the same days a year earlier; 29 February becomes the 28th.

    :param start: The first day.
    :param end: The last day.
    :return: (start, end) a year earlier.
    """

    def back(day: date) -> date:
        if day.month == 2 and day.day == 29:
            return day.replace(year=day.year - 1, day=28)
        return day.replace(year=day.year - 1)

    return back(start), back(end)


@dataclass(frozen=True)
class _Discount:
    receipt_id: int
    user_id: UUID
    type: str
    name: str
    amount_cents: int


async def _discounts(
    session: AsyncSession, user_ids: list[UUID], start: date, end: date
) -> list[_Discount]:
    lower, upper = amsterdam_range(start, end)
    rows = await session.execute(
        select(
            ReceiptDiscount.receipt_id,
            ReceiptDiscount.user_id,
            ReceiptDiscount.type,
            ReceiptDiscount.name,
            ReceiptDiscount.amount_cents,
        )
        .join(
            Receipt,
            and_(
                Receipt.id == ReceiptDiscount.receipt_id,
                Receipt.user_id == ReceiptDiscount.user_id,
            ),
        )
        .where(
            ReceiptDiscount.user_id.in_(user_ids),
            Receipt.purchased_at >= lower,
            Receipt.purchased_at < upper,
            counted(),
        )
        .order_by(ReceiptDiscount.id)
    )
    return [_Discount(*row) for row in rows]


async def _spent(session: AsyncSession, user_ids: list[UUID], start: date, end: date) -> int:
    lower, upper = amsterdam_range(start, end)
    total = await session.scalar(
        select(func.coalesce(func.sum(Receipt.total_cents), 0)).where(
            Receipt.user_id.in_(user_ids),
            Receipt.purchased_at >= lower,
            Receipt.purchased_at < upper,
            counted(),
        )
    )
    return total or 0


def _totals(
    start: date, end: date, discounts: list[_Discount], spent: int
) -> schemas.SavingsTotals:
    saved: dict[DiscountKind, int] = dict.fromkeys(KINDS, 0)
    counts: dict[DiscountKind, int] = dict.fromkeys(KINDS, 0)
    for discount in discounts:
        kind = classify_discount(discount.type, discount.name)
        saved[kind] -= discount.amount_cents
        counts[kind] += 1
    return schemas.SavingsTotals(
        period_from=start,
        period_to=end,
        saved_cents=sum(saved.values()),
        spent_cents=spent,
        kinds=[
            schemas.SavingsKind(kind=kind, saved_cents=saved[kind], count=counts[kind])
            for kind in KINDS
        ],
    )


async def savings_totals(
    session: AsyncSession, user_ids: list[UUID], start: date, end: date
) -> schemas.SavingsTotals:
    """Return what each kind of discount saved some users on some days.

    :param session: A session for the viewer; receipts have row-level security.
    :param user_ids: The buyers, from resolve_scope.
    :param start: The first Amsterdam day.
    :param end: The last Amsterdam day, included.
    :return: The totals, with every kind in KINDS order.
    :raises OverflowError: When amsterdam_range cannot hold the days.
    """
    discounts = await _discounts(session, user_ids, start, end)
    return _totals(start, end, discounts, await _spent(session, user_ids, start, end))


async def _top_products(
    session: AsyncSession, user_ids: list[UUID], start: date, end: date, discounts: list[_Discount]
) -> list[schemas.SavingsProduct]:
    by_receipt: dict[tuple[int, UUID], list[ParsedDiscount]] = defaultdict(list)
    for discount in discounts:
        if discount.type.strip().upper() in PRODUCT_TYPES:
            by_receipt[(discount.receipt_id, discount.user_id)].append(
                ParsedDiscount(discount.type.strip().upper(), discount.name, discount.amount_cents)
            )
    if not by_receipt:
        return []
    lower, upper = amsterdam_range(start, end)
    rows = await session.execute(
        select(
            ReceiptLine.receipt_id,
            ReceiptLine.user_id,
            ReceiptLine.hq_id,
            ReceiptLine.name,
            ReceiptLine.amount_cents,
            ReceiptLine.discount_flag,
            Product.webshop_id,
            Product.title,
            Product.image_url,
        )
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            Receipt.purchased_at >= lower,
            Receipt.purchased_at < upper,
            ReceiptLine.receipt_id.in_([receipt_id for receipt_id, _ in by_receipt]),
        )
        .order_by(Receipt.purchased_at, ReceiptLine.receipt_id, ReceiptLine.line_no)
    )
    lines: dict[tuple[int, UUID], list[tuple[ParsedLine, int | None, str, str | None]]] = (
        defaultdict(list)
    )
    for row in rows:
        key = (row.receipt_id, row.user_id)
        if key not in by_receipt:
            continue
        parsed = ParsedLine(
            line_no=len(lines[key]) + 1,
            hq_id=row.hq_id or 0,
            name=row.name,
            quantity=1,
            weight_amount=None,
            weight_unit=None,
            unit_price_cents=None,
            amount_cents=row.amount_cents,
            deposit_cents=0,
            discount_flag=row.discount_flag if row.discount_flag in ("B", "BB") else None,
        )
        lines[key].append((parsed, row.webshop_id, row.title or row.name, row.image_url))
    saved: dict[tuple[str, int], int] = defaultdict(int)
    times: dict[tuple[str, int], int] = defaultdict(int)
    facts: dict[tuple[str, int], tuple[int | None, int, str, str | None]] = {}
    for key, found in lines.items():
        shares = allocate_discounts([parsed for parsed, *_ in found], by_receipt[key])
        for (parsed, webshop_id, title, image_url), share in zip(found, shares, strict=True):
            if share >= 0:
                continue
            product = ("w", webshop_id) if webshop_id is not None else ("h", parsed.hq_id)
            saved[product] -= share
            times[product] += 1
            # Lines come oldest first, so the newest text wins.
            facts[product] = (webshop_id, parsed.hq_id, title, image_url)
    ranked = sorted(saved, key=lambda product: (-saved[product], facts[product][2]))
    return [
        schemas.SavingsProduct(
            webshop_id=facts[product][0],
            hq_id=facts[product][1],
            title=facts[product][2],
            image_url=facts[product][3],
            saved_cents=saved[product],
            times=times[product],
        )
        for product in ranked[:TOP_PRODUCTS]
    ]


async def savings(
    session: AsyncSession, user_ids: list[UUID], start: date, end: date
) -> schemas.Savings:
    """Return what discounts saved some users on some days, a year earlier, and on what.

    :param session: A session for the viewer; receipts have row-level security.
    :param user_ids: The buyers, from resolve_scope.
    :param start: The first Amsterdam day.
    :param end: The last Amsterdam day, included.
    :return: The totals per kind, the top products by product discount, and the totals of
        the same days a year earlier.
    :raises OverflowError: When amsterdam_range cannot hold the days or those a year earlier.
    :raises ValueError: When there is no year before the days.
    """
    discounts = await _discounts(session, user_ids, start, end)
    totals = _totals(start, end, discounts, await _spent(session, user_ids, start, end))
    before_start, before_end = previous_year(start, end)
    return schemas.Savings(
        **totals.model_dump(),
        products=await _top_products(session, user_ids, start, end, discounts),
        previous_year=await savings_totals(session, user_ids, before_start, before_end),
    )
