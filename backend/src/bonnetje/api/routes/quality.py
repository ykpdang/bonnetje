"""GET /api/data-quality: what may be wrong or missing in the caller's data."""

from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, visible_user_ids
from bonnetje.api.routes.categories import suggested_categories
from bonnetje.db.models import (
    AhAccount,
    AhUnparsed,
    HqProduct,
    LineOverride,
    Product,
    ProductEstimate,
    ProductTaxonomy,
    Receipt,
    ReceiptLine,
)
from bonnetje.lines import category_nodes, counted, load_category_tree

router = APIRouter()

# The separator between the notes of last_sync_warning (see bonnetje.sync.receipts).
WARNING_SEPARATOR = "; "


def _listed_time(value: str | None) -> datetime | None:
    """Read the time AH lists a receipt at.

    :param value: The dateTime of the receipt's list entry, as AH sent it.
    :return: The time, or None when it is missing, not a time, or has no time zone.
    """
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


async def _unparsed(session: AsyncSession, user_id: UUID) -> list[schemas.UnparsedItem]:
    """Load the caller's receipts and products that are still waiting to be read.

    :param session: A session for the caller.
    :param user_id: The caller.
    :return: The open items, newest first.
    """
    rows = await session.execute(
        select(
            AhUnparsed.id,
            AhUnparsed.kind,
            AhUnparsed.ah_id,
            AhUnparsed.ah_format,
            AhUnparsed.field_path,
            AhUnparsed.error,
            AhUnparsed.created_at,
            func.jsonb_extract_path_text(AhUnparsed.raw, "list_item", "dateTime"),
        )
        .where(AhUnparsed.user_id == user_id, AhUnparsed.resolved_at.is_(None))
        .order_by(AhUnparsed.created_at.desc(), AhUnparsed.id.desc())
    )
    return [
        schemas.UnparsedItem(
            id=row_id,
            kind=cast(Literal["receipt", "product"], kind),
            ah_id=ah_id,
            purchased_at=_listed_time(listed) if kind == "receipt" else None,
            format=fmt,
            field=field,
            error=error,
            found_at=found_at,
        )
        for row_id, kind, ah_id, fmt, field, error, found_at, listed in rows
    ]


async def _products(
    session: AsyncSession, user_id: UUID
) -> tuple[list[schemas.UncategorizedProduct], list[schemas.EstimatedProduct]]:
    """Load the bought products without an AH category that the caller has not fixed.

    The lines of the caller and their co-members count, as the caller's fixes apply to all.

    :param session: A session for the caller.
    :param user_id: The caller.
    :return: The products without any category, and those with an estimated one; each
        biggest spend first.
    """
    user_ids = await visible_user_ids(user_id, session)
    fixed = (
        select(LineOverride.hq_id)
        .where(LineOverride.user_id == user_id, LineOverride.hq_id == ReceiptLine.hq_id)
        .exists()
    )
    spent = func.sum(ReceiptLine.amount_cents + ReceiptLine.discount_share_cents).filter(counted())
    rows = await session.execute(
        select(
            ReceiptLine.hq_id,
            func.min(ReceiptLine.name),
            Product.webshop_id,
            Product.title,
            ProductEstimate.taxonomy_id,
            ProductEstimate.source_title,
            ProductEstimate.score,
            spent,
            func.max(Receipt.purchased_at),
        )
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
        .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            ReceiptLine.hq_id.is_not(None),
            ProductTaxonomy.webshop_id.is_(None),
            ~fixed,
        )
        .group_by(ReceiptLine.hq_id, Product.webshop_id, ProductEstimate.webshop_id)
        .order_by(spent.desc(), ReceiptLine.hq_id)
    )
    tree = await load_category_tree(session)
    suggestions = await suggested_categories(session, user_ids)
    uncategorized: list[schemas.UncategorizedProduct] = []
    estimated: list[schemas.EstimatedProduct] = []
    for hq_id, name, webshop_id, title, estimate, source, score, cents, last in rows:
        if hq_id is None:
            continue
        if estimate is not None and webshop_id is not None and title is not None:
            estimated.append(
                schemas.EstimatedProduct(
                    hq_id=hq_id,
                    webshop_id=webshop_id,
                    name=name,
                    title=title,
                    path=category_nodes(tree.path_of(estimate)),
                    source_title=source,
                    score=score,
                    spent_cents=cents,
                    last_bought_at=last,
                )
            )
            continue
        suggestion = None
        if hq_id in suggestions:
            taxonomy_id, suggested_from, _ = suggestions[hq_id]
            path = tree.path_of(taxonomy_id)
            if path:
                suggestion = schemas.SuggestedCategory(
                    path=category_nodes(path), title=suggested_from or ""
                )
        reason: Literal["unresolved", "no_category"] = (
            "unresolved" if webshop_id is None else "no_category"
        )
        uncategorized.append(
            schemas.UncategorizedProduct(
                hq_id=hq_id,
                webshop_id=webshop_id,
                name=name,
                title=title,
                reason=reason,
                spent_cents=cents,
                last_bought_at=last,
                suggestion=suggestion,
            )
        )
    return uncategorized, estimated


async def _unreconciled(session: AsyncSession, user_id: UUID) -> list[schemas.UnreconciledReceipt]:
    """Load the caller's receipts whose lines do not add up to the total.

    :param session: A session for the caller.
    :param user_id: The caller.
    :return: The receipts, newest first.
    """
    rows = await session.execute(
        select(
            Receipt.id,
            Receipt.purchased_at,
            Receipt.store,
            Receipt.total_cents,
            Receipt.reconcile_diff_cents,
        )
        .where(Receipt.user_id == user_id, Receipt.reconcile_diff_cents != 0)
        .order_by(Receipt.purchased_at.desc(), Receipt.id.desc())
    )
    return [
        schemas.UnreconciledReceipt(
            id=receipt_id, purchased_at=at, store=store, total_cents=total, diff_cents=diff
        )
        for receipt_id, at, store, total, diff in rows
    ]


@router.get("/data-quality")
async def data_quality(user_id: CurrentUser, session: Db) -> schemas.DataQuality:
    """Return what may be wrong or missing in the caller's data.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: Receipts and products AH sent that could not be read, products without a
        category, estimated categories, receipts that do not add up, and the notes of the
        last sync. Only the products also cover co-members' receipts.
    """
    uncategorized, estimated = await _products(session, user_id)
    account = await session.get(AhAccount, user_id)
    warning = account.last_sync_warning if account is not None else None
    return schemas.DataQuality(
        unparsed=await _unparsed(session, user_id),
        uncategorized=uncategorized,
        estimated=estimated,
        unreconciled=await _unreconciled(session, user_id),
        sync_warnings=[note for note in (warning or "").split(WARNING_SEPARATOR) if note],
        last_sync_at=account.last_sync_at if account is not None else None,
    )
