"""Fetching stored receipts and the products on them again with the current formats.

Receipts stored in an older format lack the details the current format asks for, such as
payments and VAT. refetch_receipts asks AH for each such receipt's detail again, stores the
new response and parses it with the current format. The receipt's date comes from the stored
list entry, because the detail has none.

Afterwards it runs resolve_products for the hq ids on the user's receipts whose product is
not fresh (see is_fresh in sync.products), so products in an older format or past their
refetch interval are fetched again even when no sync would reach them. This happens whether
or not any receipt was stale.

A receipt's lines and discounts are kept as they are when AH reports them the same as before,
so their ids and discount shares do not change. When AH reports them differently, they are
replaced, as a rebuild would.

The work holds the user's account lock in chunks of REFETCH_CHUNK receipts or PRODUCT_CHUNK
hq ids, so a sync waiting for the lock gets it within one chunk. It stops early when a sync
of the user is queued, running or holding the lock; running it again continues with what is
still left, since receipts in the current format and fresh products are skipped.
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient, AHGraphQLError
from bonnetje.ah.formats import CURRENT_RECEIPT_FORMAT, RECEIPT_FORMATS
from bonnetje.ah.parse import AHFormatError
from bonnetje.config import Settings
from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import AhAccount, HqProduct, Product, Receipt, ReceiptLine
from bonnetje.sync.jobs import IDLE, job_status
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.products import is_fresh, resolve_products
from bonnetje.sync.receipts import (
    error_message,
    parse_checked,
    receipt_values,
    recent_hq_ids,
    replace_lines_and_discounts,
    without_personal,
)
from bonnetje.sync.tokens import authorized_client

log = logging.getLogger("bonnetje.refetch")

REFETCH_CHUNK = 25
PRODUCT_CHUNK = 100


@dataclass(frozen=True)
class RefetchStats:
    """What refetch_receipts did.

    refetched is the number of receipts now stored in the current format; lines_changed is
    how many of those got new lines or discounts because AH reports them differently now.
    missing is the number of receipts AH no longer returns, failed the number whose new
    response does not parse; both keep what they had. remaining is the number of receipts
    not tried because a sync needed the account; run the command again for those.

    products_refetched is the number of products fetched and stored again,
    products_converted the number of hq ids sent to AH for conversion to a product, and
    products_failed the number of products set aside because they failed validation or have
    another hq id than the one converted from. products_remaining is the number of hq ids
    not tried because a sync needed the account. error is set when the work for the user
    stopped on an error, without tokens in its text.
    """

    refetched: int = 0
    lines_changed: int = 0
    missing: int = 0
    failed: int = 0
    remaining: int = 0
    products_refetched: int = 0
    products_converted: int = 0
    products_failed: int = 0
    products_remaining: int = 0
    error: str | None = None


class _Counts:
    def __init__(self) -> None:
        self.refetched = self.lines_changed = self.missing = self.failed = 0
        self.products_refetched = self.products_converted = self.products_failed = 0


@asynccontextmanager
async def _held_client(
    user_id: UUID, settings: Settings, http: httpx.AsyncClient | None, now: datetime | None
) -> AsyncGenerator[AHClient]:
    """Hold the user's account lock and yield a client with the account's token.

    :raises AccountBusy: If the lock is taken or a sync of the user is queued or running.
    """
    async with account_lock(user_id):
        state, _, _ = await job_status(user_id)
        if state != IDLE:
            raise AccountBusy(f"a sync is {state} for this user")
        client = await authorized_client(user_id, settings, path="refetch", http=http, now=now)
        try:
            yield client
        finally:
            await client.aclose()


async def refetch_receipts(
    user_id: UUID,
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> RefetchStats:
    """Fetch a user's receipts stored in an older format again, then bring products up to date.

    The products are those on the user's receipts that are stale by is_fresh or were never
    converted, whether or not any receipt was stale.

    :param user_id: The user whose receipts to fetch again, with that user's AH account.
    :param settings: The app settings.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :return: What was fetched and stored.
    :raises AccountNotLinked: If the user has no AH account.
    :raises AHAuthError: If AH rejects the tokens.
    :raises AHError: If AH cannot be reached or answers with an error other than a GraphQL
        error about one receipt.
    :raises AHFormatError: If too many products of a batch fail validation.
    """
    todo = await _stale_receipts(user_id)
    counts = _Counts()
    moment = now or datetime.now(UTC)
    receipts_left = len(todo)
    products: list[int] | None = None
    products_left = 0
    try:
        for start in range(0, len(todo), REFETCH_CHUNK):
            chunk = todo[start : start + REFETCH_CHUNK]
            receipts_left = len(todo) - start
            async with _held_client(user_id, settings, http, now) as client:
                for receipt_id in chunk:
                    await _refetch_one(client, user_id, receipt_id, counts)
        receipts_left = 0
        products = await _stale_product_hq_ids(user_id, moment)
        for start in range(0, len(products), PRODUCT_CHUNK):
            products_left = len(products) - start
            async with _held_client(user_id, settings, http, now) as client:
                await _refetch_products(
                    client, user_id, products[start : start + PRODUCT_CHUNK], counts, moment
                )
        products_left = 0
    except AccountBusy as error:
        log.info("refetch for user %s stopped: %s", user_id, error)
        if products is None:
            products_left = len(await _stale_product_hq_ids(user_id, moment))
    return _stats(counts, receipts_left, products_left)


async def refetch_users(
    settings: Settings, user_id: UUID | None = None
) -> list[tuple[UUID, RefetchStats]]:
    """Run refetch_receipts for one user, or for every user whose AH account is usable.

    :param settings: The app settings.
    :param user_id: The user; None for every user with a linked account in status ok. A
        failure for one of them is logged and recorded in that user's error, and the others
        still run.
    :return: Each user with what was done for them.
    :raises AccountNotLinked: If user_id is given, has receipts to fetch and no AH account.
    :raises AHAuthError: If user_id is given and AH rejects the tokens.
    :raises AHError: If user_id is given and AH cannot be reached.
    """
    if user_id is not None:
        return [(user_id, await refetch_receipts(user_id, settings))]
    async with system_session() as session:
        users = list((await session.execute(text("select bonnetje_all_user_ids()"))).scalars())
    results: list[tuple[UUID, RefetchStats]] = []
    for user in users:
        async with user_session(user) as session:
            account = await session.get(AhAccount, user)
            usable = account is not None and account.status == "ok"
        if not usable:
            continue
        try:
            results.append((user, await refetch_receipts(user, settings)))
        except Exception as error:
            log.exception("refetch for user %s failed", user)
            results.append((user, RefetchStats(error=error_message(error))))
    return results


def _stats(counts: _Counts, remaining: int, products_remaining: int) -> RefetchStats:
    return RefetchStats(
        counts.refetched,
        counts.lines_changed,
        counts.missing,
        counts.failed,
        remaining,
        counts.products_refetched,
        counts.products_converted,
        counts.products_failed,
        products_remaining,
    )


async def _stale_product_hq_ids(user_id: UUID, now: datetime) -> list[int]:
    """Return the hq ids on the user's receipts whose product needs a fetch, sorted.

    An hq id is included when it was never converted, or when its product is missing or not
    fresh by is_fresh. An hq id without a product (AH found none) is left out.
    """
    async with user_session(user_id) as session:
        recent = await recent_hq_ids(session, user_id, now)
        rows = await session.execute(
            select(
                ReceiptLine.hq_id,
                HqProduct.hq_id,
                HqProduct.webshop_id,
                Product.fetched_at,
                Product.ah_format,
            )
            .distinct()
            .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
            .outerjoin(Product, Product.webshop_id == HqProduct.webshop_id)
            .where(ReceiptLine.user_id == user_id, ReceiptLine.hq_id.is_not(None))
        )
        stale: set[int] = set()
        by_product: dict[int, list[int]] = {}
        product_state: dict[int, tuple[datetime | None, str | None]] = {}
        for line_hq_id, known_hq_id, webshop_id, fetched_at, ah_format in rows:
            if line_hq_id is None:
                continue
            if known_hq_id is None:
                stale.add(line_hq_id)
            elif webshop_id is not None:
                by_product.setdefault(webshop_id, []).append(line_hq_id)
                product_state[webshop_id] = (fetched_at, ah_format)
    for webshop_id, hq_ids in by_product.items():
        fetched_at, ah_format = product_state[webshop_id]
        if fetched_at is None or not is_fresh(
            fetched_at, ah_format, any(hq_id in recent for hq_id in hq_ids), now
        ):
            stale.update(hq_ids)
    return sorted(stale)


async def _refetch_products(
    client: AHClient, user_id: UUID, hq_ids: list[int], counts: _Counts, now: datetime
) -> None:
    async with user_session(user_id) as session:
        recent = await recent_hq_ids(session, user_id, now)
        stats = await resolve_products(
            session, client, user_id, hq_ids, now, recent=recent.intersection(hq_ids)
        )
    counts.products_refetched += stats.fetched
    counts.products_converted += stats.converted
    counts.products_failed += stats.quarantined + stats.hq_mismatch
    for warning in stats.warnings:
        log.info("refetch for user %s: %s", user_id, warning)


async def _stale_receipts(user_id: UUID) -> list[int]:
    """Return the ids of the user's receipts in another format than the current one, newest first.

    Receipts without a stored format have no list entry to parse with and are left out.
    """
    async with user_session(user_id) as session:
        rows = await session.execute(
            select(Receipt.id)
            .where(
                Receipt.user_id == user_id,
                Receipt.ah_format.is_not(None),
                Receipt.ah_format != CURRENT_RECEIPT_FORMAT,
            )
            .order_by(Receipt.purchased_at.desc(), Receipt.id.desc())
        )
        return list(rows.scalars())


async def _refetch_one(client: AHClient, user_id: UUID, receipt_id: int, counts: _Counts) -> None:
    fmt = CURRENT_RECEIPT_FORMAT
    async with user_session(user_id) as session:
        ah_id = await session.scalar(select(Receipt.ah_receipt_id).where(Receipt.id == receipt_id))
    if ah_id is None:
        return
    try:
        data = await client.graphql(RECEIPT_FORMATS[fmt].DETAIL_QUERY, {"id": ah_id})
    except AHGraphQLError as error:
        log.warning("receipt %s not fetched again: %s", receipt_id, error)
        counts.missing += 1
        return
    detail = without_personal(data.get("posReceiptDetails"))
    if detail is None:
        counts.missing += 1
        return
    try:
        async with user_session(user_id) as session:
            changed = await _store_refetched(session, receipt_id, detail)
    except AHFormatError as error:
        log.warning("receipt %s not stored again: %s", receipt_id, error)
        counts.failed += 1
        return
    counts.refetched += 1
    counts.lines_changed += changed


async def _store_refetched(session: AsyncSession, receipt_id: int, detail: Any) -> bool:
    """Store a receipt's new detail and parse it with the current format.

    :return: Whether the lines and discounts were replaced.
    :raises AHFormatError: If the new detail does not parse or is of another receipt.
    """
    fmt = CURRENT_RECEIPT_FORMAT
    row = await session.get(Receipt, receipt_id, with_for_update=True)
    if row is None or row.ah_format is None:
        raise AHFormatError(fmt, "id", "the stored receipt is gone")
    old_raw: dict[str, Any] = row.raw if isinstance(row.raw, dict) else {}
    item = old_raw.get("list_item")
    receipt, _ = parse_checked(fmt, item, detail)
    if receipt.ah_receipt_id != row.ah_receipt_id:
        raise AHFormatError(fmt, "id", "AH sent the detail of another receipt")
    try:
        before, _ = parse_checked(row.ah_format, item, old_raw.get("detail"))
    except (AHFormatError, KeyError):
        before = None
    same = (
        before is not None
        and before.lines == receipt.lines
        and before.discounts == receipt.discounts
    )
    for column, value in receipt_values(fmt, receipt).items():
        setattr(row, column, value)
    row.raw = {"list_item": item, "detail": detail}
    row.ah_format = fmt
    if not same:
        await replace_lines_and_discounts(session, row, receipt)
    return not same
