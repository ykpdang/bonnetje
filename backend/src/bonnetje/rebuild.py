"""Rebuilding rows from the stored AH responses, and checking AH's current response shape.

A rebuild never asks AH for anything. It parses the raw responses again:

- receipts and products whose parsed_with is not the current revision of their own format,
  for example after a translator fix raised PARSER_REV;
- when asked, the open quarantine rows, with a format version that may now accept them.

check_ah does the opposite: it asks AH for one receipt and one product with the current
format versions and reports what no longer fits.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient, AHGraphQLError
from bonnetje.ah.formats import (
    CURRENT_PRODUCT_FORMAT,
    CURRENT_RECEIPT_FORMAT,
    PRODUCT_FORMATS,
    RECEIPT_FORMATS,
    parsed_with,
    product_parsed_with,
)
from bonnetje.ah.parse import AHFormatError, reconcile
from bonnetje.ah.queries import build_convert_query
from bonnetje.config import Settings
from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import (
    AhUnparsed,
    HqProduct,
    Product,
    Receipt,
)
from bonnetje.sync.jobs import IDLE, job_status
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.products import (
    CONVERT_BATCH,
    converted_webshop_id,
    correct_open_size,
    parse_product_checked,
    product_query,
    product_values,
    record_personal_prices,
    record_prices,
    split_personal,
    store_paths,
    store_products,
    unlink_other_hq_ids,
)
from bonnetje.sync.receipts import (
    page_items,
    parse_checked,
    receipt_values,
    replace_lines_and_discounts,
    store_receipt,
)
from bonnetje.sync.tokens import authorized_client

log = logging.getLogger("bonnetje.rebuild")


@dataclass(frozen=True)
class RebuildStats:
    """What a rebuild did.

    receipts and products are the rows rebuilt. unquarantined is the number of quarantine rows
    that became receipts or products, still_failing the number the given format rejected as
    well. failed is the number of stored receipts and products whose response no longer
    parses; they keep the rows they had.
    """

    receipts: int
    products: int
    unquarantined: int
    still_failing: int
    failed: int = 0


async def rebuild(
    user_id: UUID | None = None, *, quarantine_format: str | None = None
) -> RebuildStats:
    """Rebuild receipts and products from their stored responses.

    Each receipt is parsed again with its own format and rebuilt in a transaction of its own:
    its columns are set again and its lines and discounts are deleted and inserted again. Its
    id, owner and raw response stay. Products are shared by all users, so every stale product
    is rebuilt whatever user_id is.

    :param user_id: The user whose receipts and quarantine rows to rebuild; None for all users.
    :param quarantine_format: A receipt or product format id to parse the user's open
        quarantine rows of that kind with. Accepted rows are stored like a sync stores them
        and marked resolved; rejected rows get the new error.
    :return: What was rebuilt.
    :raises ValueError: If quarantine_format is not a known format id.
    """
    kind = _kind_of(quarantine_format) if quarantine_format is not None else None
    products, failed = await _rebuild_products()
    receipts = unquarantined = still_failing = 0
    users = [user_id] if user_id is not None else await _all_user_ids()
    for user in users:
        rebuilt, failures = await _rebuild_receipts(user)
        receipts += rebuilt
        failed += failures
        if quarantine_format is not None and kind is not None:
            accepted, rejected = await _unquarantine(user, kind, quarantine_format)
            unquarantined += accepted
            still_failing += rejected
    return RebuildStats(receipts, products, unquarantined, still_failing, failed)


def _kind_of(fmt: str) -> str:
    if fmt in RECEIPT_FORMATS:
        return "receipt"
    if fmt in PRODUCT_FORMATS:
        return "product"
    raise ValueError(f"unknown format {fmt}")


def _is_stale(fmt: str | None, stored: str | None, label: Callable[[str], str]) -> bool:
    """Tell whether a row was built by another revision of its own format.

    Rows without a format, or with one this app does not know, cannot be parsed again.
    """
    try:
        return fmt is not None and stored != label(fmt)
    except KeyError:
        return False


async def _all_user_ids() -> list[UUID]:
    async with system_session() as session:
        rows = await session.execute(text("select bonnetje_all_user_ids()"))
        return list(rows.scalars())


async def _rebuild_receipts(user_id: UUID) -> tuple[int, int]:
    """Rebuild a user's stale receipts. Return how many were rebuilt and how many failed."""
    async with user_session(user_id) as session:
        rows = await session.execute(
            select(Receipt.id, Receipt.ah_format, Receipt.parsed_with)
            .where(Receipt.user_id == user_id)
            .order_by(Receipt.id)
        )
        stale = [row.id for row in rows if _is_stale(row.ah_format, row.parsed_with, parsed_with)]
    rebuilt = failed = 0
    for receipt_id in stale:
        try:
            async with user_session(user_id) as session:
                await _rebuild_receipt(session, receipt_id)
        except AHFormatError as error:
            log.warning("receipt %s not rebuilt: %s", receipt_id, error)
            failed += 1
        else:
            rebuilt += 1
    return rebuilt, failed


async def _rebuild_receipt(session: AsyncSession, receipt_id: int) -> None:
    row = await session.get(Receipt, receipt_id, with_for_update=True)
    if row is None or row.ah_format is None:
        return
    fmt = row.ah_format
    raw: dict[str, Any] = row.raw if isinstance(row.raw, dict) else {}
    receipt, _ = parse_checked(fmt, raw.get("list_item"), raw.get("detail"))
    if receipt.ah_receipt_id != row.ah_receipt_id:
        raise AHFormatError(fmt, "id", "the stored response is of another receipt")
    for column, value in receipt_values(fmt, receipt).items():
        setattr(row, column, value)
    await replace_lines_and_discounts(session, row, receipt)


async def _rebuild_products() -> tuple[int, int]:
    """Rebuild every stale product. Return how many were rebuilt and how many failed."""
    async with system_session() as session:
        rows = await session.execute(
            select(Product.webshop_id, Product.ah_format, Product.parsed_with).order_by(
                Product.webshop_id
            )
        )
        stale = [
            row.webshop_id
            for row in rows
            if _is_stale(row.ah_format, row.parsed_with, product_parsed_with)
        ]
    rebuilt = failed = 0
    for webshop_id in stale:
        try:
            async with system_session() as session:
                await _rebuild_product(session, webshop_id)
        except AHFormatError as error:
            log.warning("product %s not rebuilt: %s", webshop_id, error)
            failed += 1
        else:
            rebuilt += 1
    return rebuilt, failed


async def _rebuild_product(session: AsyncSession, webshop_id: int) -> None:
    """Parse a stored product again and set its data and category path.

    The hq id stays, because it decides which receipt lines the product is linked to.
    """
    row = await session.get(Product, webshop_id, with_for_update=True)
    if row is None or row.ah_format is None:
        return
    fmt = row.ah_format
    parsed, _ = parse_product_checked(fmt, row.raw, webshop_id)
    for column, value in product_values(fmt, parsed).items():
        setattr(row, column, value)
    if parsed.image_url is not None:
        row.image_url = parsed.image_url
    await correct_open_size(session, webshop_id, parsed.sales_unit_size)
    await store_paths(session, [parsed])
    await record_prices(session, [parsed], row.fetched_at)


async def _unquarantine(user_id: UUID, kind: str, fmt: str) -> tuple[int, int]:
    """Parse a user's open quarantine rows of one kind again with a format.

    :return: How many were accepted and how many were rejected again.
    """
    async with user_session(user_id) as session:
        rows = await session.execute(
            select(AhUnparsed.id)
            .where(
                AhUnparsed.user_id == user_id,
                AhUnparsed.kind == kind,
                AhUnparsed.resolved_at.is_(None),
            )
            .order_by(AhUnparsed.id)
        )
        ids = list(rows.scalars())
    accepted = rejected = 0
    for row_id in ids:
        try:
            async with user_session(user_id) as session:
                row = await session.get(AhUnparsed, row_id, with_for_update=True)
                if row is None:
                    continue
                if kind == "receipt":
                    await _accept_receipt(session, user_id, fmt, row)
                else:
                    await _accept_product(session, fmt, row)
                row.resolved_at = datetime.now(UTC)
        except AHFormatError as error:
            async with user_session(user_id) as session:
                await session.execute(
                    update(AhUnparsed)
                    .where(AhUnparsed.id == row_id)
                    .values(error=error.message, field_path=error.field_path)
                )
            rejected += 1
        else:
            accepted += 1
    return accepted, rejected


async def _accept_receipt(session: AsyncSession, user_id: UUID, fmt: str, row: AhUnparsed) -> None:
    """Store a quarantined receipt, unless a later sync already stored it."""
    raw: dict[str, Any] = row.raw if isinstance(row.raw, dict) else {}
    receipt, _ = parse_checked(fmt, raw.get("list_item"), raw.get("detail"))
    if receipt.ah_receipt_id != row.ah_id:
        raise AHFormatError(fmt, "id", "the stored response is of another receipt")
    existing = await session.execute(
        select(Receipt.id).where(
            Receipt.user_id == user_id, Receipt.ah_receipt_id == receipt.ah_receipt_id
        )
    )
    if existing.first() is None:
        await store_receipt(session, user_id, fmt, receipt, raw)


async def _accept_product(session: AsyncSession, fmt: str, row: AhUnparsed) -> None:
    """Store a quarantined product.

    As in the sync, the product is stored only when its own hq id was converted to it, and a
    member's own offer goes to that member's personal prices. Its fetched_at is the time it
    was quarantined, so it is fetched again when that data gets old.
    """
    if not row.ah_id.isdigit():
        raise AHFormatError(fmt, "id", "the quarantine row has no webshop id")
    webshop_id = int(row.ah_id)
    raw: dict[str, Any] = row.raw if isinstance(row.raw, dict) else {}
    parsed, _ = parse_product_checked(fmt, raw, webshop_id)
    linked = await session.execute(
        select(HqProduct.hq_id).where(
            HqProduct.hq_id == parsed.hq_id, HqProduct.webshop_id == webshop_id
        )
    )
    if linked.first() is None:
        raise AHFormatError(fmt, "hqId", "the product has another hqId than converted from")
    await unlink_other_hq_ids(session, parsed)
    shared, shared_raw, offer = split_personal(fmt, raw, parsed)
    await store_products(session, fmt, [(shared, shared_raw)], row.created_at)
    if offer is not None:
        await record_personal_prices(session, row.user_id, [offer], row.created_at)


async def check_ah(
    user_id: UUID,
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> list[str]:
    """Fetch the newest receipt and one of its products, and report what does not fit.

    The receipt and product are parsed with the current format versions. A problem is a
    response that fails the strict check, a missing or unusable optional field, a receipt
    that does not add up, a product with another hq id, or a GraphQL error (AH rejecting a
    field the query asks for). Nothing is stored, except rotated tokens when the access token
    had to be refreshed first.

    The check holds the user's account lock, shared with the sync, and refuses to start
    while a sync job of the user is queued or running, so it never refreshes the tokens at
    the same time as a sync.

    :param user_id: The user whose AH account to use.
    :param settings: The app settings.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :return: The problems, each naming the format and field; empty when all is well.
    :raises AccountBusy: If a sync holds the account lock or a sync job is queued or running.
    :raises AccountNotLinked: If the user has no AH account.
    :raises AHAuthError: If AH rejects the tokens.
    :raises AHError: If AH cannot be reached or answers with an error.
    """
    async with account_lock(user_id):
        state, _, _ = await job_status(user_id)
        if state != IDLE:
            raise AccountBusy(f"a sync is {state} for this user; try again once it has finished")
        client = await authorized_client(user_id, settings, path="check-ah", http=http, now=now)
        try:
            return await _check_receipt(client)
        finally:
            await client.aclose()


async def _check_receipt(client: AHClient) -> list[str]:
    fmt = CURRENT_RECEIPT_FORMAT
    module = RECEIPT_FORMATS[fmt]
    try:
        items = page_items(fmt, await client.graphql(module.LIST_QUERY, {"offset": 0, "limit": 1}))
        if not items:
            return [f"{fmt}: the account has no receipts to check"]
        item = items[0]
        data = await client.graphql(module.DETAIL_QUERY, {"id": item["id"]})
    except AHFormatError as error:
        return [str(error)]
    except AHGraphQLError as error:
        return [f"{fmt}: {error}"]
    detail = data.get("posReceiptDetails")
    problems: list[str] = []
    try:
        receipt, warnings = parse_checked(fmt, item, detail)
    except AHFormatError as error:
        problems.append(str(error))
    else:
        problems.extend(f"{fmt}: {warning}" for warning in warnings)
        diff = reconcile(receipt)
        if diff:
            problems.append(f"{fmt}: total: the receipt is {diff} cents off its lines")
    problems.extend(await _check_product(client, _hq_ids(detail)))
    return problems


def _hq_ids(detail: Any) -> list[int]:
    """Return the line hq ids of a receipt detail, also when it fails the strict check."""
    products = detail.get("products") if isinstance(detail, dict) else None
    ids: list[int] = []
    for line in products if isinstance(products, list) else []:
        hq_id = line.get("id") if isinstance(line, dict) else None
        if isinstance(hq_id, int) and not isinstance(hq_id, bool) and hq_id not in ids:
            ids.append(hq_id)
    return ids


async def _check_product(client: AHClient, hq_ids: list[int]) -> list[str]:
    fmt = CURRENT_PRODUCT_FORMAT
    if not hq_ids:
        return [f"{fmt}: the newest receipt has no product to check"]
    batch = hq_ids[:CONVERT_BATCH]
    try:
        converted = await client.graphql(build_convert_query(batch))
        found = [
            (hq_id, webshop_id)
            for index, hq_id in enumerate(batch)
            if (webshop_id := converted_webshop_id(converted.get(f"c{index}"))) is not None
        ]
        if not found:
            return [f"{fmt}: no product of the newest receipt could be converted"]
        hq_id, webshop_id = found[0]
        data = await client.graphql(product_query(fmt, [webshop_id]))
    except AHGraphQLError as error:
        return [f"{fmt}: {error}"]
    raw = data.get("p0")
    if raw is None:
        return [f"{fmt}: product {webshop_id} was not found"]
    try:
        parsed, warnings = parse_product_checked(fmt, raw, webshop_id)
    except AHFormatError as error:
        return [str(error)]
    problems = [f"{fmt}: {warning}" for warning in warnings]
    if parsed.hq_id != hq_id:
        problems.append(f"{fmt}: hqId: product {webshop_id} has another hqId than converted from")
    return problems
