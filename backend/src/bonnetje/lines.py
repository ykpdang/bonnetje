"""Receipt lines and receipts as the API serves them.

This is the one place lines are built, for the API, the CSV export and the anomaly
checks. A line gets its product, its AH category path and the group it counts toward.
Groups and overrides are always the viewer's, also for lines a co-member bought.

A product without an AH category counts with its estimated category, if it has one (see
bonnetje.sync.estimates); product_category gives that category in a query.

A receipt its owner excluded from statistics is left out here unless include_excluded is
set, so every statistic built on these loaders ignores it. Only the receipts list (when
asked), a receipt's page and the exports load it. A statistic that queries receipts itself filters
with counted.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import ColumnElement, Row, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.categories.resolve import GroupInfo, Path, resolve_line_group, rest_top_ids
from bonnetje.db.models import (
    CategoryGroup,
    CategoryGroupMember,
    HqProduct,
    LineOverride,
    Product,
    ProductEstimate,
    ProductSize,
    ProductTaxonomy,
    Receipt,
    ReceiptLine,
    ReceiptTag,
    Taxonomy,
)
from bonnetje.periods import amsterdam_range


@dataclass
class CategoryTree:
    """The AH taxonomy: node names and parents, with paths built on demand."""

    names: dict[int, str]
    parent_of: dict[int, int | None]
    _paths: dict[int, Path] = field(default_factory=dict, repr=False)

    def path_of(self, node_id: int) -> Path:
        """Return the path from the top level down to a node.

        :param node_id: The taxonomy node.
        :return: (id, name) pairs, top level first; [] for an unknown node.
        """
        cached = self._paths.get(node_id)
        if cached is not None:
            return cached
        path: Path = []
        seen: set[int] = set()
        current: int | None = node_id
        while current is not None and current in self.names and current not in seen:
            seen.add(current)
            path.append((current, self.names[current]))
            current = self.parent_of.get(current)
        path.reverse()
        self._paths[node_id] = path
        return path


@dataclass(frozen=True)
class ViewerCategories:
    """One user's groups and overrides, ready for resolve_line_group."""

    groups: dict[UUID, GroupInfo]
    memberships: dict[int, GroupInfo]
    overrides: dict[int, tuple[UUID | None, int | None]]
    rest_tops: set[int]


async def load_category_tree(session: AsyncSession) -> CategoryTree:
    """Load the whole AH taxonomy in one query.

    :param session: Any session; the taxonomy is shared by all users.
    :return: The tree.
    """
    rows = await session.execute(select(Taxonomy.id, Taxonomy.name, Taxonomy.parent_id))
    names: dict[int, str] = {}
    parent_of: dict[int, int | None] = {}
    for node_id, name, parent_id in rows:
        names[node_id] = name
        parent_of[node_id] = parent_id
    return CategoryTree(names, parent_of)


async def load_viewer_categories(
    session: AsyncSession, viewer_id: UUID, tree: CategoryTree
) -> ViewerCategories:
    """Load a user's groups, group members and overrides.

    :param session: A session for the viewer.
    :param viewer_id: The user whose groups and overrides apply.
    :param tree: The taxonomy, to find AH top levels that the groups split.
    :return: The viewer's categories.
    """
    group_rows = await session.execute(
        select(CategoryGroup.id, CategoryGroup.name, CategoryGroup.color).where(
            CategoryGroup.user_id == viewer_id
        )
    )
    groups = {
        group_id: GroupInfo(group_id, name, color or "") for group_id, name, color in group_rows
    }
    member_rows = await session.execute(
        select(CategoryGroupMember.taxonomy_id, CategoryGroupMember.group_id).where(
            CategoryGroupMember.user_id == viewer_id
        )
    )
    memberships = {
        taxonomy_id: groups[group_id] for taxonomy_id, group_id in member_rows if group_id in groups
    }
    override_rows = await session.execute(
        select(LineOverride.hq_id, LineOverride.category_group_id, LineOverride.taxonomy_id).where(
            LineOverride.user_id == viewer_id
        )
    )
    overrides = {hq_id: (group_id, taxonomy_id) for hq_id, group_id, taxonomy_id in override_rows}
    return ViewerCategories(
        groups, memberships, overrides, rest_top_ids(memberships, tree.parent_of)
    )


def counted() -> ColumnElement[bool]:
    """Return the condition that the receipt in a query counts in statistics.

    :return: A SQL condition on Receipt: its owner did not exclude it.
    """
    return Receipt.excluded.is_(False)


def product_category() -> ColumnElement[int | None]:
    """Return the category of the product in a query: AH's, else the estimated one.

    The query must outer join ProductTaxonomy and ProductEstimate on the product.

    :return: The taxonomy id, as a SQL expression; null when the product has neither.
    """
    return func.coalesce(ProductTaxonomy.taxonomy_id, ProductEstimate.taxonomy_id)


def category_is_estimated() -> ColumnElement[bool]:
    """Tell whether product_category is an estimate, in the same query.

    :return: A SQL condition.
    """
    return and_(ProductTaxonomy.taxonomy_id.is_(None), ProductEstimate.taxonomy_id.is_not(None))


def category_nodes(path: Path) -> list[schemas.CategoryNode]:
    """Turn a category path into API nodes.

    :param path: (id, name) pairs.
    :return: The nodes, in the same order.
    """
    return [schemas.CategoryNode(id=node_id, name=name) for node_id, name in path]


def _line(row: Row, tree: CategoryTree, viewer: ViewerCategories) -> schemas.Line:
    hq_id: int | None = row.hq_id
    path = tree.path_of(row.taxonomy_id) if row.taxonomy_id is not None else []
    override = viewer.overrides.get(hq_id) if hq_id is not None else None
    group, drill_path, effective_path = resolve_line_group(
        path,
        override,
        viewer.memberships,
        viewer.groups,
        viewer.rest_tops,
        tree.path_of,
    )
    return schemas.Line(
        id=row.id,
        receipt_id=row.receipt_id,
        user_id=row.user_id,
        purchased_at=row.purchased_at,
        # The receipt parser always stores an hq id; 0 stands in for a line without one.
        hq_id=hq_id if hq_id is not None else 0,
        webshop_id=row.webshop_id,
        name=row.name,
        title=row.title,
        image_url=row.image_url,
        quantity=row.quantity,
        weight_amount=row.weight_amount,
        weight_unit=row.weight_unit,
        unit_price_cents=row.unit_price_cents,
        amount_cents=row.amount_cents,
        sales_unit_size=row.sales_unit_size,
        discount_share_cents=row.discount_share_cents,
        net_cents=row.amount_cents + row.discount_share_cents,
        deposit_cents=row.deposit_cents,
        discount_flag=cast(Literal["B", "BB"] | None, row.discount_flag),
        category_path=category_nodes(effective_path),
        group=schemas.LineGroup(
            key=group.key, kind=group.kind, name=group.name, color=group.color, rest=group.rest
        ),
        drill_path=category_nodes(drill_path),
        category_estimated=bool(row.category_estimated) and override is None,
        excluded=row.excluded,
    )


async def select_lines(
    session: AsyncSession,
    viewer_id: UUID,
    *conditions: ColumnElement[bool],
    include_excluded: bool = False,
) -> list[schemas.Line]:
    """Load the lines that match some conditions, with products, paths and groups.

    Each line gets the product's size at the time it was bought. It runs one query for the
    lines and, when there are any, one for the taxonomy and three for the viewer's
    categories.

    :param session: A session for the viewer.
    :param viewer_id: The user whose groups and overrides apply.
    :param conditions: Filters on ReceiptLine, Receipt, HqProduct, Product, ProductTaxonomy
        and ProductEstimate.
    :param include_excluded: Also load the lines of receipts excluded from statistics.
    :return: The lines, ordered by purchase time and then id.
    """
    if not include_excluded:
        conditions = (*conditions, counted())
    query = (
        select(
            ReceiptLine.id,
            ReceiptLine.receipt_id,
            ReceiptLine.user_id,
            ReceiptLine.hq_id,
            ReceiptLine.name,
            ReceiptLine.quantity,
            ReceiptLine.weight_amount,
            ReceiptLine.weight_unit,
            ReceiptLine.unit_price_cents,
            ReceiptLine.amount_cents,
            ReceiptLine.deposit_cents,
            ReceiptLine.discount_flag,
            ReceiptLine.discount_share_cents,
            Receipt.purchased_at,
            Receipt.excluded,
            Product.webshop_id,
            Product.title,
            Product.image_url,
            ProductSize.sales_unit_size,
            product_category().label("taxonomy_id"),
            category_is_estimated().label("category_estimated"),
        )
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
        .outerjoin(
            ProductSize,
            and_(
                ProductSize.webshop_id == Product.webshop_id,
                ProductSize.valid_from <= Receipt.purchased_at,
                or_(ProductSize.valid_to.is_(None), Receipt.purchased_at < ProductSize.valid_to),
            ),
        )
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
        .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
        .where(*conditions)
        .order_by(Receipt.purchased_at, ReceiptLine.id)
    )
    rows = list(await session.execute(query))
    if not rows:
        return []
    tree = await load_category_tree(session)
    viewer = await load_viewer_categories(session, viewer_id, tree)
    return [_line(row, tree, viewer) for row in rows]


async def load_lines(
    session: AsyncSession,
    user_ids: list[UUID],
    start: date,
    end: date,
    viewer_id: UUID,
    *,
    include_excluded: bool = False,
) -> list[schemas.Line]:
    """Load the lines that some users bought on some Amsterdam days.

    :param session: A session for the viewer.
    :param user_ids: The buyers, from resolve_scope.
    :param start: The first day.
    :param end: The last day, included.
    :param viewer_id: The user whose groups and overrides apply.
    :param include_excluded: Also load the lines of receipts excluded from statistics.
    :return: The lines, ordered by purchase time and then id.
    :raises OverflowError: When amsterdam_range cannot hold the days.
    """
    lower, upper = amsterdam_range(start, end)
    return await select_lines(
        session,
        viewer_id,
        ReceiptLine.user_id.in_(user_ids),
        Receipt.purchased_at >= lower,
        Receipt.purchased_at < upper,
        include_excluded=include_excluded,
    )


def has_tag(tags: list[str]) -> ColumnElement[bool]:
    """Return the condition that the receipt in a query has one of some tags.

    :param tags: The tags; case does not matter.
    :return: A SQL condition correlated to Receipt.
    """
    return (
        select(ReceiptTag.receipt_id)
        .where(
            ReceiptTag.receipt_id == Receipt.id,
            ReceiptTag.user_id == Receipt.user_id,
            func.lower(ReceiptTag.tag).in_([tag.lower() for tag in tags]),
        )
        .correlate(Receipt)
        .exists()
    )


async def load_tags(session: AsyncSession, receipt_ids: list[int]) -> dict[int, list[str]]:
    """Load the tags of some receipts.

    :param session: A session for the caller; tags of receipts it cannot see are left out.
    :param receipt_ids: The receipts.
    :return: The tags per receipt, A to Z regardless of case; receipts without tags are
        missing.
    """
    if not receipt_ids:
        return {}
    rows = await session.execute(
        select(ReceiptTag.receipt_id, ReceiptTag.tag)
        .where(ReceiptTag.receipt_id.in_(receipt_ids))
        .order_by(func.lower(ReceiptTag.tag), ReceiptTag.tag)
    )
    found: dict[int, list[str]] = {}
    for receipt_id, tag in rows:
        found.setdefault(receipt_id, []).append(tag)
    return found


def receipt_line_count() -> ColumnElement[int]:
    """Count the lines of the receipt in the surrounding query.

    :return: A scalar subquery correlated to Receipt.
    """
    return (
        select(func.count())
        .where(ReceiptLine.receipt_id == Receipt.id, ReceiptLine.user_id == Receipt.user_id)
        .correlate(Receipt)
        .scalar_subquery()
    )


async def select_receipts(
    session: AsyncSession,
    *conditions: ColumnElement[bool],
    limit: int | None = None,
    order: list[ColumnElement[Any]] | None = None,
    include_excluded: bool = False,
) -> list[schemas.Receipt]:
    """Load the receipts that match some conditions, with their line counts and tags.

    :param session: A session for the caller.
    :param conditions: Filters on Receipt; receipt_line_count and has_tag may be used in
        them.
    :param limit: The most receipts to return, in order; None for all.
    :param order: The sort order; newest first when None.
    :param include_excluded: Also load receipts excluded from statistics.
    :return: The receipts.
    """
    if not include_excluded:
        conditions = (*conditions, counted())
    line_count = receipt_line_count()
    if order is None:
        order = [Receipt.purchased_at.desc(), Receipt.id.desc()]
    rows = list(
        await session.execute(
            select(
                Receipt.id,
                Receipt.user_id,
                Receipt.purchased_at,
                Receipt.store,
                Receipt.total_cents,
                Receipt.discount_total_cents,
                Receipt.stamps_cents,
                line_count.label("line_count"),
                Receipt.excluded,
            )
            .where(*conditions)
            .order_by(*order)
            .limit(limit)
        )
    )
    tags = await load_tags(session, [row.id for row in rows])
    return [
        schemas.Receipt.model_validate({**row._mapping, "tags": tags.get(row.id, [])})
        for row in rows
    ]


async def load_receipts(
    session: AsyncSession,
    user_ids: list[UUID],
    start: date,
    end: date,
    *conditions: ColumnElement[bool],
    order: list[ColumnElement[Any]] | None = None,
    include_excluded: bool = False,
) -> list[schemas.Receipt]:
    """Load the receipts of some users on some Amsterdam days.

    :param session: A session for the caller.
    :param user_ids: The buyers, from resolve_scope.
    :param start: The first day.
    :param end: The last day, included.
    :param conditions: More filters, as for select_receipts.
    :param order: The sort order; newest first when None.
    :param include_excluded: Also load receipts excluded from statistics.
    :return: The receipts.
    :raises OverflowError: When amsterdam_range cannot hold the days.
    """
    lower, upper = amsterdam_range(start, end)
    return await select_receipts(
        session,
        Receipt.user_id.in_(user_ids),
        Receipt.purchased_at >= lower,
        Receipt.purchased_at < upper,
        *conditions,
        order=order,
        include_excluded=include_excluded,
    )
