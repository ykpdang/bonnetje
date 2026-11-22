"""Endpoints for the dashboard: lines, receipts and their tags, product purchases and the
summary."""

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.stores import IN_STORE
from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db, resolve_scope, visible_user_ids
from bonnetje.api.errors import ApiError
from bonnetje.api.schemas import BIGINT_MAX, BIGINT_MIN
from bonnetje.db.models import (
    AppUser,
    CatalogueProduct,
    HqProduct,
    LineOverride,
    Product,
    ProductEstimate,
    ProductTaxonomy,
    Receipt,
    ReceiptDiscount,
    ReceiptLine,
    ReceiptTag,
)
from bonnetje.export import lines_to_csv
from bonnetje.lines import (
    category_is_estimated,
    category_nodes,
    counted,
    has_tag,
    load_category_tree,
    load_lines,
    load_receipts,
    load_tags,
    product_category,
    receipt_line_count,
    select_lines,
    select_receipts,
)
from bonnetje.periods import amsterdam_range
from bonnetje.product_facts import (
    catalogue_facts,
    catalogue_price,
    personal_offer,
    product_facts,
    today_price,
)
from bonnetje.stores import store_info, store_statuses, viewer_store

router = APIRouter()

DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"

Scope = Annotated[str, Query(description='"me" or "household:<uuid>"')]


@dataclass(frozen=True)
class DayRange:
    """Inclusive Amsterdam days from the from and to query parameters."""

    start: date
    end: date


def day_range(
    from_: Annotated[str, Query(alias="from", pattern=DATE_PATTERN)],
    to: Annotated[str, Query(pattern=DATE_PATTERN)],
) -> DayRange:
    """Read the from and to query parameters.

    :param from_: The first day, YYYY-MM-DD.
    :param to: The last day, YYYY-MM-DD, included.
    :return: The days.
    :raises ApiError: 422 invalid_request when a day does not exist, from is after to,
        or the range does not fit in a timestamp.
    """
    try:
        start, end = date.fromisoformat(from_), date.fromisoformat(to)
    except ValueError:
        raise ApiError(422, "invalid_request", "from and to must be real dates") from None
    if start > end:
        raise ApiError(422, "invalid_request", "from must not be after to")
    try:
        amsterdam_range(start, end)
    except OverflowError:
        raise ApiError(422, "invalid_request", "from and to are out of range") from None
    return DayRange(start, end)


Days = Annotated[DayRange, Depends(day_range)]


@router.get("/summary")
async def summary(user_id: CurrentUser, session: Db, scope: Scope) -> schemas.Summary:
    """Return when the scope's first counted receipt was and how many counted receipts it has.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The first purchase time (None without receipts) and the receipt count, both
        without the receipts the owner excluded.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    first, count = (
        await session.execute(
            select(func.min(Receipt.purchased_at), func.count()).where(
                Receipt.user_id.in_(user_ids), counted()
            )
        )
    ).one()
    return schemas.Summary(first_purchase_at=first, receipt_count=count)


@router.get("/lines")
async def lines(user_id: CurrentUser, session: Db, scope: Scope, days: Days) -> list[schemas.Line]:
    """Return the scope's receipt lines on some days, grouped by the caller's groups.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param days: The from and to days.
    :return: The lines, ordered by purchase time and then id.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    return await load_lines(session, user_ids, days.start, days.end, user_id)


@router.get("/export.csv")
async def export_csv(user_id: CurrentUser, session: Db, scope: Scope, days: Days) -> Response:
    """Download the scope's receipt lines on some days as CSV.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param days: The from and to days.
    :return: UTF-8 CSV with a byte order mark, so Excel reads accents correctly.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    found = await load_lines(
        session, user_ids, days.start, days.end, user_id, include_excluded=True
    )
    members = None
    if scope != "me":
        rows = await session.execute(
            select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(user_ids))
        )
        members = {member_id: name or "" for member_id, name in rows}
    body = "\ufeff" + lines_to_csv(found, members)
    filename = f"bonnetje-{days.start.isoformat()}-{days.end.isoformat()}.csv"
    return Response(
        body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


ReceiptSort = Literal["date", "total", "items", "store"]
Cents = Annotated[int | None, Query(ge=BIGINT_MIN, le=BIGINT_MAX)]
Count = Annotated[int | None, Query(ge=0, le=BIGINT_MAX)]


def _receipt_order(sort: ReceiptSort, order: Literal["asc", "desc"] | None) -> list[Any]:
    """Return the ORDER BY of the receipts list.

    :param sort: The column to sort by.
    :param order: "asc" or "desc"; None sorts the store A to Z and the others from the
        newest, largest or longest.
    :return: The order, ending in the newest first so equal values keep a fixed order.
    """
    direction = order or ("asc" if sort == "store" else "desc")
    column = {
        "date": Receipt.purchased_at,
        "total": Receipt.total_cents,
        "items": receipt_line_count(),
        "store": Receipt.store,
    }[sort]
    first = column.asc() if direction == "asc" else column.desc()
    return [first.nulls_last(), Receipt.purchased_at.desc(), Receipt.id.desc()]


@router.get("/receipts")
async def receipts(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    days: Days,
    sort: Annotated[ReceiptSort, Query()] = "date",
    order: Annotated[Literal["asc", "desc"] | None, Query()] = None,
    min_total: Cents = None,
    max_total: Cents = None,
    min_items: Count = None,
    max_items: Count = None,
    store: Annotated[list[str] | None, Query()] = None,
    tag: Annotated[list[str] | None, Query()] = None,
    excluded: Annotated[Literal["include", "only"] | None, Query()] = None,
) -> list[schemas.Receipt]:
    """Return the scope's receipts on some days, filtered and sorted.

    Receipts excluded from statistics are left out unless excluded asks for them.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param days: The from and to days.
    :param sort: "date", "total", "items" (the number of lines) or "store".
    :param order: "asc" or "desc"; by default the store sorts A to Z and the others
        from the newest, largest or longest.
    :param min_total: The lowest total in cents, included.
    :param max_total: The highest total in cents, included.
    :param min_items: The fewest lines, included.
    :param max_items: The most lines, included.
    :param store: Stores to keep, by their exact name; repeat for several.
    :param tag: Keep receipts with any of these tags, regardless of case; repeat for
        several.
    :param excluded: "include" lists the excluded receipts with the others, "only" lists
        just them.
    :return: The receipts.
    :raises ApiError: 422 invalid_request when a minimum is above its maximum; 404
        not_found for a household the user is not in.
    """
    for low, high in ((min_total, max_total), (min_items, max_items)):
        if low is not None and high is not None and low > high:
            raise ApiError(422, "invalid_request", "a minimum must not be above its maximum")
    conditions: list[ColumnElement[bool]] = []
    if min_total is not None:
        conditions.append(Receipt.total_cents >= min_total)
    if max_total is not None:
        conditions.append(Receipt.total_cents <= max_total)
    if min_items is not None:
        conditions.append(receipt_line_count() >= min_items)
    if max_items is not None:
        conditions.append(receipt_line_count() <= max_items)
    if store:
        conditions.append(Receipt.store.in_(store))
    if tag:
        conditions.append(has_tag(tag))
    if excluded == "only":
        conditions.append(Receipt.excluded.is_(True))
    user_ids = await resolve_scope(scope, user_id, session)
    return await load_receipts(
        session,
        user_ids,
        days.start,
        days.end,
        *conditions,
        order=_receipt_order(sort, order),
        include_excluded=excluded is not None,
    )


@router.get("/tags")
async def tags(user_id: CurrentUser, session: Db, scope: Scope) -> list[schemas.TagCount]:
    """Return the tags on the scope's receipts, at any time.

    Tags that differ only in case count as one, under the spelling that sorts first.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The tags, most used first, then A to Z.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    key = func.lower(ReceiptTag.tag)
    count = func.count()
    rows = await session.execute(
        select(func.min(ReceiptTag.tag), count)
        .where(ReceiptTag.user_id.in_(user_ids))
        .group_by(key)
        .order_by(count.desc(), key)
    )
    return [schemas.TagCount(tag=tag, receipts=found) for tag, found in rows]


async def _own_spelling(session: AsyncSession, user_id: UUID, tags: list[str]) -> list[str]:
    """Tidy tags and write each the way the user already wrote it on another receipt.

    :param session: A session for the user.
    :param user_id: The user.
    :param tags: The tags as given.
    :return: The tags with inner runs of spaces made one, each once regardless of case,
        in the order given.
    """
    tidy: dict[str, str] = {}
    for tag in tags:
        text = " ".join(tag.split())
        tidy.setdefault(text.lower(), text)
    if not tidy:
        return []
    rows = await session.execute(
        select(func.lower(ReceiptTag.tag), func.min(ReceiptTag.tag))
        .where(ReceiptTag.user_id == user_id, func.lower(ReceiptTag.tag).in_(list(tidy)))
        .group_by(func.lower(ReceiptTag.tag))
    )
    known = {lowered: spelling for lowered, spelling in rows}
    return [known.get(lowered, text) for lowered, text in tidy.items()]


@router.patch("/receipts/{receipt_id}")
async def update_receipt(
    receipt_id: schemas.RowId, body: schemas.ReceiptUpdate, user_id: CurrentUser, session: Db
) -> schemas.ReceiptMarks:
    """Change the tags of one of the caller's receipts, or whether it is excluded.

    :param receipt_id: The receipt.
    :param body: The new tags and excluded flag; a field left out stays as it is.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The receipt's tags, A to Z, and whether it is excluded.
    :raises ApiError: 404 not_found when the caller cannot see the receipt; 403 not_owner
        when it is a household member's.
    """
    owner_id = await session.scalar(select(Receipt.user_id).where(Receipt.id == receipt_id))
    if owner_id is None:
        raise ApiError(404, "not_found", "Receipt not found")
    if owner_id != user_id:
        raise ApiError(403, "not_owner", "Only the receipt's owner can change it")
    if body.excluded is not None:
        await session.execute(
            update(Receipt)
            .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
            .values(excluded=body.excluded)
        )
    if body.tags is not None:
        # Two saves of the same receipt at once would each delete and insert the tags and
        # collide; the second waits for the first.
        await session.scalar(
            select(Receipt.id)
            .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
            .with_for_update()
        )
        wanted = await _own_spelling(session, user_id, body.tags)
        await session.execute(
            delete(ReceiptTag).where(
                ReceiptTag.receipt_id == receipt_id, ReceiptTag.user_id == user_id
            )
        )
        session.add_all(
            ReceiptTag(receipt_id=receipt_id, user_id=user_id, tag=tag) for tag in wanted
        )
        await session.flush()
    excluded = await session.scalar(select(Receipt.excluded).where(Receipt.id == receipt_id))
    found = await load_tags(session, [receipt_id])
    return schemas.ReceiptMarks(excluded=bool(excluded), tags=found.get(receipt_id, []))


@router.get("/stores")
async def stores(user_id: CurrentUser, session: Db, scope: Scope) -> list[str]:
    """Return the stores on the scope's receipts, at any time.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The store names A to Z, each once; receipts without a store are left out.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    rows = await session.scalars(
        select(Receipt.store)
        .where(Receipt.user_id.in_(user_ids), Receipt.store.is_not(None))
        .distinct()
        .order_by(Receipt.store)
    )
    return [name for name in rows if name is not None]


@router.get("/receipts/{receipt_id}")
async def receipt_detail(
    receipt_id: schemas.RowId, user_id: CurrentUser, session: Db
) -> schemas.ReceiptDetail:
    """Return one of the caller's or a co-member's receipts, with lines and discounts.

    :param receipt_id: The receipt.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The receipt.
    :raises ApiError: 404 not_found when the receipt does not exist or belongs to someone
        the caller shares no household with.
    """
    user_ids = await visible_user_ids(user_id, session)
    found = await select_receipts(
        session, Receipt.id == receipt_id, Receipt.user_id.in_(user_ids), include_excluded=True
    )
    if not found:
        raise ApiError(404, "not_found", "Receipt not found")
    receipt = found[0]
    receipt_lines = await select_lines(
        session,
        user_id,
        ReceiptLine.receipt_id == receipt.id,
        ReceiptLine.user_id == receipt.user_id,
        include_excluded=True,
    )
    discounts = await session.execute(
        select(ReceiptDiscount.type, ReceiptDiscount.name, ReceiptDiscount.amount_cents)
        .where(
            ReceiptDiscount.receipt_id == receipt.id,
            ReceiptDiscount.user_id == receipt.user_id,
        )
        .order_by(ReceiptDiscount.id)
    )
    return schemas.ReceiptDetail(
        **receipt.model_dump(),
        lines=receipt_lines,
        discounts=[
            schemas.Discount(type=kind, name=name, amount_cents=amount)
            for kind, name, amount in discounts
        ],
    )


@router.get("/products/{webshop_id}")
async def product_detail(
    request: Request, webshop_id: schemas.RowId, user_id: CurrentUser, session: Db, scope: Scope
) -> schemas.ProductDetail:
    """Return a product, every purchase of it in the scope, and what AH tells about it.

    A product that is only in the catalogue, or that the scope never bought, is returned with
    its shared info and no purchases.

    :param request: The request, for the app settings.
    :param webshop_id: The product.
    :param user_id: The logged-in user; their own offer and their store are included.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The product, its purchases (oldest first), its facts, today's price, the user's
        own offer and whether the user's store carries it. The category is the user's own fix
        if there is one, else AH's, else the estimate. Without a fetched product, the facts
        and price are the catalogue's.
    :raises ApiError: 404 not_found for a product in neither the product table nor the
        catalogue, or a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    found = (
        await session.execute(
            select(
                Product,
                product_category().label("taxonomy_id"),
                category_is_estimated().label("estimated"),
                ProductEstimate.source_title,
            )
            .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
            .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
            .where(Product.webshop_id == webshop_id)
        )
    ).one_or_none()
    product = found.Product if found is not None else None
    listed = await session.get(CatalogueProduct, webshop_id)
    info = product or listed
    if info is None:
        raise ApiError(404, "not_found", "Product not found")
    hq_id = info.hq_id
    if hq_id is None:
        hq_id = await session.scalar(
            select(func.min(HqProduct.hq_id)).where(HqProduct.webshop_id == webshop_id)
        )
    # The viewer's own fix beats AH's category and any estimate, as it does on their lines.
    hq_ids = select(HqProduct.hq_id).where(HqProduct.webshop_id == webshop_id)
    same_product = LineOverride.hq_id.in_(hq_ids)
    if hq_id is not None:
        same_product = or_(LineOverride.hq_id == hq_id, same_product)
    overrides = (
        await session.execute(
            select(LineOverride.taxonomy_id).where(LineOverride.user_id == user_id, same_product)
        )
    ).all()
    fixed = [taxonomy_id for (taxonomy_id,) in overrides if taxonomy_id is not None]
    ah_taxonomy_id = found.taxonomy_id if found is not None else None
    if ah_taxonomy_id is None and listed is not None:
        ah_taxonomy_id = listed.taxonomy_id
    taxonomy_id = min(fixed) if fixed else ah_taxonomy_id
    estimated = found is not None and bool(found.estimated) and not overrides
    path = []
    if taxonomy_id is not None:
        path = (await load_category_tree(session)).path_of(taxonomy_id)
    lines = await select_lines(
        session,
        user_id,
        HqProduct.webshop_id == webshop_id,
        ReceiptLine.user_id.in_(user_ids),
        include_excluded=True,
    )
    return schemas.ProductDetail(
        product=schemas.Product(
            webshop_id=info.webshop_id,
            hq_id=hq_id,
            title=info.title,
            brand=info.brand,
            sales_unit_size=info.sales_unit_size,
            image_url=info.image_url,
            category_path=category_nodes(path),
            category_estimated=estimated,
            estimated_from=found.source_title if found is not None and estimated else None,
        ),
        facts=(product_facts(product.ah_format, product.raw) if product is not None else None)
        or (catalogue_facts(listed) if listed is not None else None),
        today=(today_price(product) if product is not None else None)
        or (catalogue_price(listed) if listed is not None else None),
        personal_offer=await personal_offer(session, user_id, webshop_id),
        store=await _store_status(request, session, user_id, webshop_id),
        purchases=[
            schemas.Purchase(
                receipt_id=line.receipt_id,
                user_id=line.user_id,
                purchased_at=line.purchased_at,
                quantity=line.quantity,
                weight_amount=line.weight_amount,
                weight_unit=line.weight_unit,
                unit_price_cents=line.unit_price_cents,
                amount_cents=line.amount_cents,
                sales_unit_size=line.sales_unit_size,
                net_cents=line.net_cents,
                bonus=line.discount_flag is not None,
                excluded=line.excluded,
            )
            for line in lines
        ],
    )


async def _store_status(
    request: Request, session: AsyncSession, user_id: UUID, webshop_id: int
) -> schemas.StoreStatus | None:
    """Tell whether the viewer's store carries a product, when that is known."""
    store = await viewer_store(session, user_id, await request_settings(request))
    if store is None:
        return None
    known = (await store_statuses(session, store.id, [webshop_id])).get(webshop_id)
    if known is None:
        return None
    return schemas.StoreStatus(
        in_store=known.status == IN_STORE, checked_at=known.checked_at, store=store_info(store)
    )
