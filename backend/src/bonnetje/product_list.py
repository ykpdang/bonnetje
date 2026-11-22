"""The product list: every product on a scope's receipts, totalled in the database.

A product is a webshop product. Receipt lines whose product is not known (no webshop id)
are listed per hq id, with their receipt text. Category and group filters work per line,
like the category list on the overview: with the viewer's overrides and groups, and with a
product's estimated category when AH gives it none. A product on receipts excluded from
statistics is listed too, but only the other receipts count toward what was spent and how
often it was bought; excluded_times says how many excluded receipts it is on.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import ColumnElement, and_, case, distinct, false, func, literal, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import QueryableAttribute

from bonnetje.api import schemas
from bonnetje.categories.resolve import resolve_line_group
from bonnetje.db.models import (
    CatalogueProduct,
    HqProduct,
    LineOverride,
    Product,
    ProductEstimate,
    ProductTaxonomy,
    Receipt,
    ReceiptLine,
)
from bonnetje.lines import (
    CategoryTree,
    category_is_estimated,
    counted,
    load_category_tree,
    load_viewer_categories,
    product_category,
)
from bonnetje.periods import amsterdam_range
from bonnetje.prices import shelf_price_cents
from bonnetje.stores import carried

type ProductSort = Literal["spent", "times", "last", "name"]

# Letters with accents and the plain letters they fold to, matched by position.
_ACCENTED = "ÀÁÂÃÄÅàáâãäåÈÉÊËèéêëÌÍÎÏìíîïÒÓÔÕÖØòóôõöøÙÚÛÜùúûüÝýÿÇçÑñ"
_PLAIN = "AAAAAAaaaaaaEEEEeeeeIIIIiiiiOOOOOOooooooUUUUuuuuYyyCcNn"
_LIKE_ESCAPE = "\\"


@dataclass(frozen=True)
class ProductFilters:
    """What to list.

    :param query: Words that must each appear in the title, brand or a receipt text.
    :param taxonomy_id: An AH category; lines in it or below it count.
    :param group_key: A key of the category list: "group:<uuid>", "ah:<id>" or "unknown".
    :param days: Inclusive Amsterdam days the lines were bought on, or None for all.
    :param store_id: Only products this AH store carries, as AH last said, or None for all.
    """

    query: str = ""
    taxonomy_id: int | None = None
    group_key: str | None = None
    days: tuple[date, date] | None = None
    store_id: int | None = None


def _fold(expr: ColumnElement[Any] | QueryableAttribute[Any]) -> ColumnElement[str]:
    """Lower-case a text and drop the accents of common Latin letters.

    :param expr: The text.
    :return: The folded text, as a SQL expression.
    """
    return func.lower(func.translate(expr, _ACCENTED, _PLAIN))


def _escape_like(text: str) -> str:
    return (
        text.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )


def _contains(column: QueryableAttribute[Any], word: str) -> ColumnElement[bool]:
    pattern = func.concat("%", _fold(literal(_escape_like(word))), "%")
    return _fold(func.coalesce(column, "")).like(pattern, escape=_LIKE_ESCAPE)


def _descendants(tree: CategoryTree, node_id: int) -> set[int]:
    """Return a node and every node below it.

    :param tree: The taxonomy.
    :param node_id: The node.
    :return: The ids; empty for an unknown node.
    """
    if node_id not in tree.names:
        return set()
    children: dict[int, list[int]] = {}
    for child, parent in tree.parent_of.items():
        if parent is not None:
            children.setdefault(parent, []).append(child)
    found = {node_id}
    stack = [node_id]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


async def _group_condition(
    session: AsyncSession, viewer_id: UUID, tree: CategoryTree, key: str
) -> ColumnElement[bool]:
    """Match the lines that count toward one entry of the viewer's category list.

    A group override puts a line in that group. Otherwise the line's category, or the
    category of a taxonomy override, decides through resolve_line_group; a line without
    one is unknown.

    :param session: A session for the viewer.
    :param viewer_id: The user whose groups and overrides apply.
    :param tree: The taxonomy.
    :param key: "group:<uuid>", "ah:<id>" or "unknown".
    :return: A condition on the line query of list_products.
    """
    category = func.coalesce(LineOverride.taxonomy_id, product_category())
    no_group_override = LineOverride.category_group_id.is_(None)
    if key == "unknown":
        return and_(no_group_override, category.is_(None))
    viewer = await load_viewer_categories(session, viewer_id, tree)
    nodes = [
        node_id
        for node_id in tree.names
        if resolve_line_group(
            tree.path_of(node_id),
            None,
            viewer.memberships,
            viewer.groups,
            viewer.rest_tops,
            tree.path_of,
        )[0].key
        == key
    ]
    by_category = and_(no_group_override, category.in_(nodes))
    if key.startswith("group:"):
        group_id = UUID(key.removeprefix("group:"))
        if group_id not in viewer.groups:
            return false()
        return or_(LineOverride.category_group_id == group_id, by_category)
    return by_category


async def list_products(
    session: AsyncSession,
    user_ids: list[UUID],
    viewer_id: UUID,
    filters: ProductFilters,
    sort: ProductSort,
    limit: int,
    offset: int,
) -> schemas.ProductList:
    """List the products some users bought, with what they spent on each.

    :param session: A session for the viewer.
    :param user_ids: The buyers, from resolve_scope.
    :param viewer_id: The user whose groups and overrides apply.
    :param filters: What to list.
    :param sort: "spent" and "times" put the most first, "last" the most recent, "name"
        sorts by title (or receipt text) from A to Z.
    :param limit: The most products to return.
    :param offset: How many products to skip.
    :return: One page of products and how many match in all.
    :raises OverflowError: When amsterdam_range cannot hold the days.
    """
    webshop_id = Product.webshop_id
    unknown_hq_id = case((webshop_id.is_(None), ReceiptLine.hq_id))
    conditions: list[ColumnElement[bool]] = [ReceiptLine.user_id.in_(user_ids)]
    if filters.store_id is not None:
        conditions.append(webshop_id.in_(carried(filters.store_id)))
    if filters.days is not None:
        lower, upper = amsterdam_range(*filters.days)
        conditions += [Receipt.purchased_at >= lower, Receipt.purchased_at < upper]
    if filters.taxonomy_id is not None or filters.group_key is not None:
        tree = await load_category_tree(session)
        if filters.taxonomy_id is not None:
            category = func.coalesce(LineOverride.taxonomy_id, product_category())
            conditions.append(category.in_(_descendants(tree, filters.taxonomy_id)))
        if filters.group_key is not None:
            conditions.append(await _group_condition(session, viewer_id, tree, filters.group_key))

    # A word may match the title or brand, or the receipt text of any of the lines.
    matches = [
        func.bool_or(
            or_(
                _contains(Product.title, word),
                _contains(Product.brand, word),
                _contains(ReceiptLine.name, word),
            )
        )
        for word in filters.query.split()
    ]
    totals_query = (
        select(
            webshop_id.label("webshop_id"),
            unknown_hq_id.label("unknown_hq_id"),
            func.min(ReceiptLine.hq_id).label("hq_id"),
            func.coalesce(
                func.sum(ReceiptLine.amount_cents + ReceiptLine.discount_share_cents).filter(
                    counted()
                ),
                0,
            ).label("spent_cents"),
            func.count(distinct(ReceiptLine.receipt_id)).filter(counted()).label("times_bought"),
            func.count(distinct(ReceiptLine.receipt_id))
            .filter(Receipt.excluded.is_(True))
            .label("excluded_times"),
            func.max(Receipt.purchased_at).label("last_bought_at"),
            func.min(ReceiptLine.name).label("first_name"),
            func.bool_or(and_(category_is_estimated(), LineOverride.hq_id.is_(None))).label(
                "category_estimated"
            ),
        )
        .select_from(ReceiptLine)
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
        .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
        .outerjoin(
            LineOverride,
            and_(LineOverride.user_id == viewer_id, LineOverride.hq_id == ReceiptLine.hq_id),
        )
        .where(*conditions)
        .group_by(webshop_id, unknown_hq_id)
    )
    if matches:
        totals_query = totals_query.having(and_(*matches))
    totals = totals_query.subquery()

    total = await session.scalar(select(func.count()).select_from(totals)) or 0
    name = func.lower(func.coalesce(Product.title, totals.c.first_name))
    order = {
        "spent": [totals.c.spent_cents.desc()],
        "times": [totals.c.times_bought.desc(), totals.c.spent_cents.desc()],
        "last": [totals.c.last_bought_at.desc()],
        "name": [name],
    }[sort]
    rows = list(
        await session.execute(
            select(
                totals,
                Product.title,
                Product.brand,
                Product.sales_unit_size,
                Product.image_url,
            )
            .outerjoin(Product, Product.webshop_id == totals.c.webshop_id)
            .order_by(
                *order,
                name,
                totals.c.webshop_id.nulls_last(),
                totals.c.unknown_hq_id.nulls_last(),
            )
            .limit(limit)
            .offset(offset)
        )
    )
    latest = await _latest_lines(
        session,
        user_ids,
        [row.webshop_id for row in rows if row.webshop_id is not None],
        [row.unknown_hq_id for row in rows if row.unknown_hq_id is not None],
    )
    items = []
    for row in rows:
        last = latest.get((row.webshop_id, row.unknown_hq_id))
        items.append(
            schemas.ProductRow(
                webshop_id=row.webshop_id,
                hq_id=row.hq_id,
                title=row.title,
                name=last.name if last is not None else row.first_name,
                brand=row.brand,
                sales_unit_size=row.sales_unit_size,
                image_url=row.image_url,
                spent_cents=row.spent_cents,
                times_bought=row.times_bought,
                excluded_times=row.excluded_times,
                last_bought_at=row.last_bought_at,
                shelf_price_cents=last.shelf_price_cents if last is not None else None,
                weighed=last is not None and last.weighed,
                category_estimated=bool(row.category_estimated),
            )
        )
    return schemas.ProductList(items=items, total=total)


type CatalogueSort = Literal["name", "price"]


async def list_catalogue(
    session: AsyncSession,
    user_ids: list[UUID],
    query: str,
    taxonomy_id: int | None,
    sort: CatalogueSort,
    limit: int,
    offset: int,
    store_id: int | None = None,
) -> schemas.CatalogueList:
    """List the products of AH's range, whether or not the scope bought them.

    Products the last crawls did not find are left out. Each word of the query must appear
    in the title or brand, ignoring case and accents. The title search scans the table; the
    range is a few tens of thousands of rows, which is fast enough that no index is kept
    for it. The category filter uses the index on the category.

    :param session: A session for the viewer; receipt lines have row-level security.
    :param user_ids: The buyers, from resolve_scope.
    :param query: Words that must each appear in the title or brand.
    :param taxonomy_id: An AH category; products in it or below it are listed.
    :param sort: "name" sorts by title from A to Z, "price" by price per kg or litre from
        low to high, with products without one last.
    :param limit: The most products to return.
    :param offset: How many products to skip.
    :param store_id: Only products this AH store carries, as AH last said, or None for all.
    :return: One page of products and how many match in all.
    """
    conditions: list[ColumnElement[bool]] = [CatalogueProduct.gone_at.is_(None)]
    if store_id is not None:
        conditions.append(CatalogueProduct.webshop_id.in_(carried(store_id)))
    if taxonomy_id is not None:
        tree = await load_category_tree(session)
        conditions.append(CatalogueProduct.taxonomy_id.in_(_descendants(tree, taxonomy_id)))
    for word in query.split():
        conditions.append(
            or_(_contains(CatalogueProduct.title, word), _contains(CatalogueProduct.brand, word))
        )
    total = (
        await session.scalar(select(func.count()).select_from(CatalogueProduct).where(*conditions))
        or 0
    )
    name = _fold(CatalogueProduct.title)
    order = {
        "name": [name],
        "price": [
            CatalogueProduct.unit_price_cents.asc().nulls_last(),
            CatalogueProduct.shelf_cents.asc().nulls_last(),
            name,
        ],
    }[sort]
    found = list(
        await session.scalars(
            select(CatalogueProduct)
            .where(*conditions)
            .order_by(*order, CatalogueProduct.webshop_id)
            .limit(limit)
            .offset(offset)
        )
    )
    times = await _times_bought(session, user_ids, found)
    return schemas.CatalogueList(
        items=[
            schemas.CatalogueRow(
                webshop_id=row.webshop_id,
                title=row.title,
                brand=row.brand,
                sales_unit_size=row.sales_unit_size,
                image_url=row.image_url,
                shelf_cents=row.shelf_cents,
                unit_price_cents=row.unit_price_cents,
                unit_price_unit=cast(Literal["kg", "l"] | None, row.unit_price_unit),
                times_bought=times.get(row.webshop_id, 0),
            )
            for row in found
        ],
        total=total,
    )


async def _times_bought(
    session: AsyncSession, user_ids: list[UUID], products: list[CatalogueProduct]
) -> dict[int, int]:
    """Count the receipts of some users that a catalogue product is on.

    :param session: A session for the viewer.
    :param user_ids: The buyers.
    :param products: The products; a line belongs to one by its hq id or its webshop id.
    :return: The number of counted receipts by webshop id; products never bought are left out.
    """
    if not products:
        return {}
    webshop_ids = [row.webshop_id for row in products]
    hq_ids = [row.hq_id for row in products if row.hq_id is not None]
    rows = await session.execute(
        select(ReceiptLine.receipt_id, ReceiptLine.hq_id, HqProduct.webshop_id)
        .distinct()
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            counted(),
            or_(HqProduct.webshop_id.in_(webshop_ids), ReceiptLine.hq_id.in_(hq_ids)),
        )
    )
    by_hq = {row.hq_id: row.webshop_id for row in products if row.hq_id is not None}
    receipts: dict[int, set[int]] = {}
    for receipt_id, hq_id, webshop_id in rows:
        owner = webshop_id if webshop_id is not None else by_hq.get(hq_id or 0)
        if owner is not None:
            receipts.setdefault(owner, set()).add(receipt_id)
    return {owner: len(found) for owner, found in receipts.items()}


@dataclass(frozen=True)
class _LatestLine:
    name: str
    shelf_price_cents: int | None
    weighed: bool


async def _latest_lines(
    session: AsyncSession, user_ids: list[UUID], webshop_ids: list[int], hq_ids: list[int]
) -> dict[tuple[int | None, int | None], _LatestLine]:
    """Find the newest line of some products, at any time.

    :param session: A session for the viewer.
    :param user_ids: The buyers.
    :param webshop_ids: Known products.
    :param hq_ids: Receipt products without a known webshop product.
    :return: The newest line's receipt text and shelf price by (webshop id, None) for a
        known product and (None, hq id) for the others.
    """
    if not webshop_ids and not hq_ids:
        return {}
    unknown_hq_id = case((Product.webshop_id.is_(None), ReceiptLine.hq_id))
    rows = await session.execute(
        select(
            Product.webshop_id,
            unknown_hq_id.label("unknown_hq_id"),
            ReceiptLine.name,
            ReceiptLine.quantity,
            ReceiptLine.weight_amount,
            ReceiptLine.weight_unit,
            ReceiptLine.unit_price_cents,
            ReceiptLine.amount_cents,
        )
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            or_(
                Product.webshop_id.in_(webshop_ids),
                and_(Product.webshop_id.is_(None), ReceiptLine.hq_id.in_(hq_ids)),
            ),
        )
        .ext(distinct_on(Product.webshop_id, unknown_hq_id))
        .order_by(
            Product.webshop_id,
            unknown_hq_id,
            Receipt.purchased_at.desc(),
            ReceiptLine.id.desc(),
        )
    )
    return {
        (row.webshop_id, row.unknown_hq_id): _LatestLine(
            name=row.name,
            shelf_price_cents=shelf_price_cents(
                row.quantity,
                row.weight_amount,
                row.weight_unit,
                row.unit_price_cents,
                row.amount_cents,
            ),
            weighed=row.weight_amount is not None,
        )
        for row in rows
    }
