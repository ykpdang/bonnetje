"""The pattern file the public demo makes up its receipts from.

build_profile describes one user's shopping without copying a receipt: the products they
bought, with their prices over time, how often and how many of each they buy, the weekdays and
hours of their trips, how big their trips are, and how often they get a Bonus discount, return
deposit or buy a line without a known product. Titles, pictures, categories and facts come
from the product, catalogue and taxonomy tables, which are the same for every user.

The pattern holds no name, email, id of a user, household or receipt, AH receipt id, member or
account data, store, payment or tag. Only the user's own receipts are read, also when they share
a household, and receipts they excluded from statistics are left out.

Days are Amsterdam days, counted back from today (days ago), so the demo can end the history on
its visitor's day. Weekdays run from 0 (Monday) to 6 and hours from 0 to 23, in Amsterdam time.
A trip is a receipt with at least one line.
"""

from collections import Counter
from collections.abc import Sequence
from datetime import date
from statistics import mean
from typing import Any
from uuid import UUID

from sqlalchemy import Row, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.db.engine import user_session
from bonnetje.db.models import (
    AppUser,
    CatalogueProduct,
    HqProduct,
    Product,
    ProductEstimate,
    ProductTaxonomy,
    Receipt,
    ReceiptLine,
)
from bonnetje.insights.deposits import RETURN_METHOD
from bonnetje.lines import CategoryTree, counted, load_category_tree, product_category
from bonnetje.periods import AMSTERDAM, amsterdam_range
from bonnetje.prices import shelf_price_cents, units_bought
from bonnetje.product_facts import catalogue_facts, product_facts

PATTERN_VERSION = 1
# The most trip sizes and weights of a weighed product the pattern lists.
MAX_TRIP_SIZES = 200
MAX_WEIGHTS = 10
# Shares and fractions are rounded to this many decimals, weights in kg to WEIGHT_DIGITS.
DIGITS = 4
WEIGHT_DIGITS = 3


class UnknownUser(LookupError):
    """No user has the given id."""


class NoTrips(LookupError):
    """The user has no counted receipt with lines up to today."""


def _share(part: float, whole: float) -> float:
    return round(part / whole, DIGITS) if whole else 0.0


def _spread[T](values: Sequence[T], most: int) -> list[T]:
    """Return at most some values, taken evenly from the first to the last.

    :param values: The values, in order.
    :param most: The most values to return; at least 2.
    :return: All values when there are no more than most, else most of them.
    """
    if len(values) <= most:
        return list(values)
    step = (len(values) - 1) / (most - 1)
    return [values[round(index * step)] for index in range(most)]


def _number(value: float) -> int | float:
    return int(value) if value.is_integer() else value


def _product(
    key: int,
    found: Row,
    listed: CatalogueProduct | None,
    lines: list[Row],
    days: dict[int, int],
    trip_days: list[int],
    tree: CategoryTree,
) -> dict[str, Any]:
    """Describe one product of the user's receipts.

    :param key: The product's number in the pattern.
    :param found: The product row with its category as taxonomy_id.
    :param listed: The product's catalogue row, if any.
    :param lines: The user's lines of the product, oldest first.
    :param days: Days ago per receipt id.
    :param trip_days: Days ago of every trip.
    :param tree: The AH taxonomy.
    :return: The product's entry in the pattern.
    """
    product: Product = found.Product
    weighed = 2 * sum(line.weight_amount is not None for line in lines) > len(lines)
    same_kind = [line for line in lines if (line.weight_amount is not None) == weighed]
    prices: list[list[int]] = []
    for line in same_kind:
        price = shelf_price_cents(
            line.quantity, line.weight_amount, line.weight_unit, line.unit_price_cents, line.amount_cents
        )
        if price is not None and (not prices or prices[-1][1] != price):
            prices.append([days[line.receipt_id], price])
    first, last = days[lines[0].receipt_id], days[lines[-1].receipt_id]
    in_window = sum(1 for day in trip_days if last <= day <= first)
    quantities = Counter(line.quantity for line in same_kind) if not weighed else Counter()
    weights = sorted(
        float(bought[0])
        for line in same_kind
        if weighed and (bought := units_bought(line.quantity, line.weight_amount, line.weight_unit, None))
    )
    discounted = [line for line in lines if line.discount_share_cents < 0]
    offs = [-line.discount_share_cents / line.amount_cents for line in discounted if line.amount_cents > 0]
    deposits = Counter(
        round(line.deposit_cents / line.quantity) for line in lines if line.deposit_cents > 0 and line.quantity > 0
    )
    facts = product_facts(product.ah_format, product.raw) or (catalogue_facts(listed) if listed else None)
    hq_ids = [line.hq_id for line in lines]
    return {
        "key": key,
        "webshop_id": product.webshop_id,
        "hq_id": product.hq_id if product.hq_id is not None else min(hq_ids),
        "title": product.title,
        "name": Counter(line.name for line in lines).most_common(1)[0][0],
        "brand": product.brand,
        "sales_unit_size": product.sales_unit_size,
        "image_url": product.image_url,
        "taxonomy_id": found.taxonomy_id if found.taxonomy_id in tree.names else None,
        "weighed": weighed,
        "deposit_cents": deposits.most_common(1)[0][0] if deposits else 0,
        "prices": prices,
        "first_days_ago": first,
        "last_days_ago": last,
        "trip_share": _share(len({line.receipt_id for line in lines}), in_window),
        "quantities": [[_number(q), _share(n, len(same_kind))] for q, n in sorted(quantities.items())],
        "weights": [round(weight, WEIGHT_DIGITS) for weight in _spread(weights, MAX_WEIGHTS)],
        "bonus_share": _share(len(discounted), len(lines)),
        "bonus_off": round(mean(offs), DIGITS) if offs else 0.0,
        "facts": facts.model_dump(mode="json") if facts is not None else None,
    }


def _taxonomy(tree: CategoryTree, used: set[int]) -> list[dict[str, Any]]:
    """Return the categories some products use, with their ancestors.

    :param tree: The AH taxonomy.
    :param used: The categories of the products.
    :return: The nodes, by id; a parent that is not in the taxonomy is given as None.
    """
    nodes = {node for taxonomy_id in used for node, _ in tree.path_of(taxonomy_id)}
    return [
        {
            "id": node,
            "name": tree.names[node],
            "parent_id": parent if (parent := tree.parent_of.get(node)) in nodes else None,
        }
        for node in sorted(nodes)
    ]


def _returns_deposit(extras: Any) -> bool | None:
    """Tell whether a receipt has a deposit return among its payments.

    :param extras: The receipt's extras.
    :return: None when the receipt lists no payments.
    """
    payments = extras.get("payments") if isinstance(extras, dict) else None
    if not isinstance(payments, list):
        return None
    return any(isinstance(payment, dict) and payment.get("method") == RETURN_METHOD for payment in payments)


async def _load(
    session: AsyncSession, user_id: UUID, today: date
) -> tuple[list[Row], list[Row], list[Row], dict[int, CatalogueProduct], CategoryTree]:
    """Load the user's counted receipts and lines up to today, and the products on them.

    :param session: A session for the user.
    :param user_id: The user; household members' receipts are left out.
    :param today: The last Amsterdam day to load.
    :return: The receipts, the lines (oldest first) with the product's webshop_id, the products
        with their category as taxonomy_id, the catalogue rows by webshop id, and the taxonomy.
    """
    upper = amsterdam_range(today, today)[1]
    mine = (Receipt.user_id == user_id, counted(), Receipt.purchased_at < upper)
    receipts = list(await session.execute(select(Receipt.id, Receipt.purchased_at, Receipt.extras).where(*mine)))
    lines = list(
        await session.execute(
            select(
                ReceiptLine.receipt_id,
                ReceiptLine.hq_id,
                ReceiptLine.name,
                ReceiptLine.quantity,
                ReceiptLine.weight_amount,
                ReceiptLine.weight_unit,
                ReceiptLine.unit_price_cents,
                ReceiptLine.amount_cents,
                ReceiptLine.deposit_cents,
                ReceiptLine.discount_share_cents,
                Product.webshop_id,
            )
            .join(Receipt, and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id))
            .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
            .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
            .where(ReceiptLine.user_id == user_id, *mine)
            .order_by(Receipt.purchased_at, ReceiptLine.id)
        )
    )
    webshop_ids = sorted({line.webshop_id for line in lines if line.webshop_id is not None})
    products = list(
        await session.execute(
            select(Product, product_category().label("taxonomy_id"))
            .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
            .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
            .where(Product.webshop_id.in_(webshop_ids))
            .order_by(Product.webshop_id)
        )
    )
    listed = await session.scalars(select(CatalogueProduct).where(CatalogueProduct.webshop_id.in_(webshop_ids)))
    return receipts, lines, products, {item.webshop_id: item for item in listed}, await load_category_tree(session)


async def build_profile(user_id: UUID, today: date) -> dict[str, Any]:
    """Build the pattern file of one user's shopping.

    :param user_id: The user.
    :param today: The Amsterdam day the days ago count back from; later receipts are left out.
    :return: The pattern, ready for JSON.
    :raises UnknownUser: When no user has the id.
    :raises NoTrips: When the user has no counted receipt with lines up to today.
    """
    async with user_session(user_id) as session:
        if await session.scalar(select(AppUser.id).where(AppUser.id == user_id)) is None:
            raise UnknownUser(f"user {user_id} not found")
        receipts, lines, products, listed, tree = await _load(session, user_id, today)
    sizes = Counter(line.receipt_id for line in lines)
    trips = [receipt for receipt in receipts if receipt.id in sizes]
    if not trips:
        raise NoTrips(f"user {user_id} has no counted receipts with lines")
    local = {receipt.id: receipt.purchased_at.astimezone(AMSTERDAM) for receipt in trips}
    days = {receipt_id: (today - at.date()).days for receipt_id, at in local.items()}
    history_days = max(days.values())
    weekdays = Counter(at.weekday() for at in local.values())
    hours = Counter(at.hour for at in local.values())

    by_product: dict[int, list[Row]] = {}
    for line in lines:
        if line.webshop_id is not None:
            by_product.setdefault(line.webshop_id, []).append(line)
    trip_days = list(days.values())
    entries = []
    for key, found in enumerate(products, start=1):
        webshop_id = found.Product.webshop_id
        entries.append(_product(key, found, listed.get(webshop_id), by_product[webshop_id], days, trip_days, tree))
    returns = [found for receipt in receipts if (found := _returns_deposit(receipt.extras)) is not None]
    return {
        "version": PATTERN_VERSION,
        "history_days": history_days,
        "taxonomy": _taxonomy(tree, {entry["taxonomy_id"] for entry in entries if entry["taxonomy_id"] is not None}),
        "products": entries,
        "trips": {
            "per_week": round(len(trips) * 7 / (history_days + 1), DIGITS),
            "weekday": [_share(weekdays[weekday], len(trips)) for weekday in range(7)],
            "hour": [_share(hours[hour], len(trips)) for hour in range(24)],
            "sizes": _spread(sorted(sizes.values()), MAX_TRIP_SIZES),
        },
        "deposit_return_share": _share(sum(returns), len(returns)),
        "unknown_line_share": _share(sum(line.webshop_id is None for line in lines), len(lines)),
    }
