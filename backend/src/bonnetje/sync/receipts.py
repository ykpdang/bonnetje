"""The per-account sync: new receipts from AH, then their products.

AH lists receipts newest first. The sync pages through the list until it reaches a receipt it
already has, then imports the new ones oldest first, each in its own transaction. When a sync
stops early, the stored receipts are therefore the oldest new ones, and the next sync picks up
everything newer without leaving gaps.

The member id, the Bonus card number and gift cards are removed from every receipt response
before it is stored or quarantined.

After the receipts, the sync resolves the products of the new receipts and of everything the
user bought within RECENT_PURCHASES; the latter are fetched again weekly, so their price
history gets a point each week. Then it fetches the user's staples again when their last
fetch is about a day old, so their current offers are known (see bonnetje.sync.staples).
Last, it searches AH for a category for the user's products that have none (see
bonnetje.sync.estimates). A failed offer refresh or search only adds a warning.
"""

import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHAuthError, AHClient, AHError
from bonnetje.ah.formats import (
    CURRENT_RECEIPT_FORMAT,
    RECEIPT_FORMATS,
    parse_receipt,
    parsed_with,
)
from bonnetje.ah.parse import (
    AHFormatError,
    ParsedReceipt,
    ParsedReceiptExtras,
    check_ranges,
    reconcile,
)
from bonnetje.config import Settings
from bonnetje.db.engine import user_session
from bonnetje.db.models import (
    AhAccount,
    AhUnparsed,
    HqProduct,
    Receipt,
    ReceiptDiscount,
    ReceiptLine,
)
from bonnetje.sync.discounts import allocate_discounts
from bonnetje.sync.estimates import estimate_categories
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.products import resolve_products
from bonnetje.sync.staples import refresh_staple_offers
from bonnetje.sync.tokens import LoginExpired, authorized_client

log = logging.getLogger("bonnetje.sync")

PAGE_SIZE = 50
# Products bought this recently are fetched again more often, to follow their prices.
RECENT_PURCHASES = timedelta(days=180)
PERSONAL_KEYS = frozenset({"memberId", "bonusCardId", "giftCards"})
MAX_UNRECONCILED_SHARE = 0.2
MIN_RECEIPTS_TO_CHECK = 5
RECENT_RECEIPTS = 10
# check-ah takes a few seconds; a sync that finds the lock held waits that out.
SYNC_LOCK_WAIT_SECONDS = 120.0
MAX_MESSAGE_CHARS = 500
CATEGORY_SEARCH_STOPPED = "Category search stopped"
OFFER_REFRESH_STOPPED = "Offer refresh stopped"
UNRECONCILED = "Receipts don't add up: AH may have changed its format"

Progress = Callable[[int, int | None], Awaitable[None]]

_WARNING_PLACE = re.compile(r"^(?P<text>.+) on (?P<unit>line|discount) \d+$")


@dataclass(frozen=True)
class SyncResult:
    """What a sync did. new_receipts is the number of receipts it stored."""

    new_receipts: int


class UnreconciledReceiptsError(AHFormatError):
    """Too many of a sync's new receipts have lines that do not add up to the total."""


async def sync_account(
    user_id: UUID,
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
    progress: Progress | None = None,
) -> SyncResult:
    """Import a user's new AH receipts and resolve their products.

    Rotated tokens are committed before any receipt work. Every failure after that is
    recorded on the account as last_sync_error, without tokens, before it is raised.
    Receipts stored before a failure stay.

    The sync holds the user's account lock, as everything that uses the tokens does, so two
    token refreshes for the same account never run at once (see bonnetje.sync.tokens).

    :param user_id: The user to sync.
    :param settings: The app settings.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :param progress: Called with (receipts done, new receipts) once the list is read and
        after each stored receipt.
    :return: How many receipts were stored.
    :raises AccountBusy: If another holder of the account lock still holds it after
        SYNC_LOCK_WAIT_SECONDS.
    :raises AccountNotLinked: If the user has no AH account.
    :raises AHAuthError: If AH rejects the tokens, also after one refresh. LoginExpired,
        when AH rejected the refresh token, marks the account needs_relink.
    :raises AHFormatError: If an AH response does not match the current format, too many new
        receipts do not add up, or too many products fail validation.
    :raises AHError: If AH cannot be reached or answers with an error; RefreshFailed when
        that happened to a refresh.
    """
    now = now or datetime.now(UTC)
    async with account_lock(user_id, wait_seconds=SYNC_LOCK_WAIT_SECONDS):
        client = await authorized_client(user_id, settings, path="sync", http=http, now=now)
        try:
            return await _sync(client, user_id, now, progress)
        except LoginExpired:
            raise
        except AHAuthError as error:
            # AH rejected even a refreshed access token; refresh first on the next sync.
            await _set_account(
                user_id, last_sync_error=error_message(error), access_expires_at=None
            )
            raise
        except Exception as error:
            await _set_account(user_id, last_sync_error=error_message(error))
            raise
        finally:
            await client.aclose()


async def _set_account(user_id: UUID, **values: Any) -> None:
    async with user_session(user_id) as session:
        await session.execute(
            update(AhAccount).where(AhAccount.user_id == user_id).values(**values)
        )


def error_message(error: Exception) -> str:
    """Return a short text for last_sync_error.

    AH client, format and account lock errors are written without tokens, so their text is
    used. Any other error is named by its type only, because its text may hold anything.
    """
    if isinstance(error, UnreconciledReceiptsError):
        return UNRECONCILED
    if isinstance(error, AHError | AHFormatError | AccountBusy):
        return _shorten(str(error))
    return f"Sync failed: {type(error).__name__}"


def _shorten(text: str) -> str:
    if len(text) <= MAX_MESSAGE_CHARS:
        return text
    return text[: MAX_MESSAGE_CHARS - 3] + "..."


async def _sync(
    client: AHClient, user_id: UUID, now: datetime, progress: Progress | None
) -> SyncResult:
    fmt = CURRENT_RECEIPT_FORMAT
    new_items = await _new_list_items(client, user_id, fmt)
    total = len(new_items)
    if progress is not None:
        await progress(0, total)
    warnings: Counter[tuple[str, str]] = Counter()
    notes: list[str] = []
    hq_ids: set[int] = set()
    unreconciled = 0
    for done, item in enumerate(reversed(new_items), start=1):
        data = await client.graphql(RECEIPT_FORMATS[fmt].DETAIL_QUERY, {"id": item["id"]})
        detail = without_personal(data.get("posReceiptDetails"))
        raw = {"list_item": item, "detail": detail}
        try:
            receipt, receipt_warnings = parse_checked(fmt, item, detail)
        except AHFormatError as error:
            await _quarantine(user_id, fmt, item["id"], raw, error)
            raise
        if reconcile(receipt):
            unreconciled += 1
        warnings.update(_warning_key(text) for text in receipt_warnings)
        if receipt.discounts and not receipt.lines:
            notes.append(f"receipt {receipt.ah_receipt_id}: discounts without lines")
        async with user_session(user_id) as session:
            await store_receipt(session, user_id, fmt, receipt, raw)
        hq_ids.update(line.hq_id for line in receipt.lines)
        if progress is not None:
            await progress(done, total)
    if total >= MIN_RECEIPTS_TO_CHECK and unreconciled > MAX_UNRECONCILED_SHARE * total:
        raise UnreconciledReceiptsError(
            fmt, "total", f"{unreconciled} of {total} new receipts do not add up"
        )
    async with user_session(user_id) as session:
        hq_ids.update(await _unconverted_hq_ids(session, user_id))
        recent = await recent_hq_ids(session, user_id, now)
        stats = await resolve_products(
            session, client, user_id, hq_ids | recent, now, recent=recent
        )
        log.info(
            "sync of user %s: %d new receipts, %d product requests, %d products fetched",
            user_id,
            total,
            stats.requests,
            stats.fetched,
        )
        try:
            # A savepoint, so a failed refresh cannot undo the products stored above.
            async with session.begin_nested():
                staples = await refresh_staple_offers(session, client, user_id, now)
            log.info("offers of user %s: %d staple requests", user_id, staples.requests)
        except AHAuthError:
            raise
        except (AHError, AHFormatError) as error:
            log.warning("offer refresh of user %s stopped: %s", user_id, error)
            notes.append(f"{OFFER_REFRESH_STOPPED}: {error_message(error)}")
        try:
            await estimate_categories(session, client, user_id, now)
        except AHAuthError:
            raise
        except AHError as error:
            log.warning("category search of user %s stopped: %s", user_id, error)
            notes.append(f"{CATEGORY_SEARCH_STOPPED}: {error_message(error)}")
        summary = _warning_lines(fmt, warnings) + notes + stats.warnings
        if await _recent_unreconciled(session, user_id):
            summary.insert(0, UNRECONCILED)
        await session.execute(
            update(AhAccount)
            .where(AhAccount.user_id == user_id)
            .values(
                last_sync_at=now,
                last_sync_error=None,
                last_sync_warning=_shorten("; ".join(summary)) if summary else None,
            )
        )
    return SyncResult(new_receipts=total)


async def _new_list_items(client: AHClient, user_id: UUID, fmt: str) -> list[dict[str, Any]]:
    """Page through the receipt list until a page holds a known receipt or is empty.

    :return: The unknown list items, newest first.
    """
    new: list[dict[str, Any]] = []
    seen: set[str] = set()
    offset = 0
    while True:
        data = await client.graphql(
            RECEIPT_FORMATS[fmt].LIST_QUERY, {"offset": offset, "limit": PAGE_SIZE}
        )
        items = page_items(fmt, data)
        if not items:
            return new
        async with user_session(user_id) as session:
            known = set(
                (
                    await session.execute(
                        select(Receipt.ah_receipt_id).where(
                            Receipt.user_id == user_id,
                            Receipt.ah_receipt_id.in_([item["id"] for item in items]),
                        )
                    )
                ).scalars()
            )
        for item in items:
            if item["id"] not in known and item["id"] not in seen:
                seen.add(item["id"])
                new.append(item)
        if known:
            return new
        offset += PAGE_SIZE


def page_items(fmt: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the entries of one receipt list page.

    :param fmt: The format id the page was requested with.
    :param data: The GraphQL data of the list query.
    :return: The list items, each with a string id.
    :raises AHFormatError: If the list or an id is missing.
    """
    page = data.get("posReceiptsPage")
    items = page.get("posReceipts") if isinstance(page, dict) else None
    if not isinstance(items, list):
        raise AHFormatError(fmt, "posReceiptsPage.posReceipts", "receipt list missing")
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise AHFormatError(fmt, f"posReceiptsPage.posReceipts.{index}.id", "id missing")
    return items


def parse_checked(fmt: str, item: Any, detail: Any) -> tuple[ParsedReceipt, list[str]]:
    """Parse a receipt with a format version and check its ranges.

    :param fmt: The format id.
    :param item: The receipt's entry from the receipt list.
    :param detail: The receipt detail, as AH sent it.
    :return: The receipt and warnings about optional fields.
    :raises KeyError: If the format id is unknown.
    :raises AHFormatError: If the response does not match the format or an amount is out of
        range. The error names the format.
    """
    if not isinstance(item, dict):
        raise AHFormatError(fmt, "list_item", "receipt list item missing")
    if not isinstance(detail, dict):
        raise AHFormatError(fmt, "posReceiptDetails", "receipt detail missing")
    receipt, warnings = parse_receipt(fmt, item, detail)
    try:
        check_ranges(receipt)
    except AHFormatError as error:
        raise AHFormatError(error.format_id or fmt, error.field_path, error.message) from None
    return receipt, warnings


async def _quarantine(
    user_id: UUID, fmt: str, ah_id: str, raw: dict[str, Any], error: AHFormatError
) -> None:
    """Store a failed receipt in ah_unparsed, in a transaction of its own.

    An open row of the same receipt is replaced, so each receipt has at most one open row.
    """
    async with user_session(user_id) as session:
        await session.execute(
            delete(AhUnparsed).where(
                AhUnparsed.user_id == user_id,
                AhUnparsed.kind == "receipt",
                AhUnparsed.ah_id == ah_id,
                AhUnparsed.resolved_at.is_(None),
            )
        )
        session.add(
            AhUnparsed(
                user_id=user_id,
                kind="receipt",
                ah_id=ah_id,
                ah_format=fmt,
                parsed_with=parsed_with(fmt),
                raw=raw,
                error=error.message,
                field_path=error.field_path,
            )
        )


def without_personal(value: Any) -> Any:
    """Return a copy of an AH response without the member's personal fields.

    The member id, the Bonus card number and gift cards are removed at any depth. They are
    never stored, also not in quarantine.

    :param value: Decoded JSON.
    :return: The copy.
    """
    if isinstance(value, dict):
        return {
            key: without_personal(item) for key, item in value.items() if key not in PERSONAL_KEYS
        }
    if isinstance(value, list):
        return [without_personal(item) for item in value]
    return value


def extras_json(extras: ParsedReceiptExtras | None) -> dict[str, Any] | None:
    """Return the JSON summary stored in receipt.extras.

    :param extras: The receipt's extra details, or None for formats without them.
    :return: The VAT per rate, the payments, the loyalty points earned and the number of
        savings stamps bought; None without extras.
    """
    if extras is None:
        return None
    return {
        "vat": [asdict(rate) for rate in extras.vat],
        "payments": [asdict(payment) for payment in extras.payments],
        "promotions": [asdict(promotion) for promotion in extras.promotions],
        "stamps_quantity": extras.stamps_quantity,
    }


def receipt_values(fmt: str, receipt: ParsedReceipt) -> dict[str, Any]:
    """Return the receipt columns that are built from a parsed receipt.

    These are the columns a rebuild sets again; the id, owner, AH receipt id, raw response and
    format stay as stored.

    :param fmt: The format id the receipt was parsed with.
    :param receipt: The parsed receipt.
    :return: Column values, including parsed_with and reconcile_diff_cents.
    """
    extras = receipt.extras
    return {
        "purchased_at": receipt.purchased_at,
        "total_cents": receipt.total_cents,
        "discount_total_cents": receipt.discount_total_cents,
        "stamps_cents": receipt.stamps_cents,
        "store": receipt.store,
        "parsed_with": parsed_with(fmt),
        "reconcile_diff_cents": reconcile(receipt),
        "store_type": extras.store_type if extras else None,
        "ah_discount_total_cents": extras.ah_discount_total_cents if extras else None,
        "change_cents": extras.change_cents if extras else None,
        "vat_cents": extras.vat_total_cents if extras else None,
        "extras": extras_json(extras),
    }


def add_lines_and_discounts(
    session: AsyncSession, receipt_id: int, user_id: UUID, receipt: ParsedReceipt
) -> None:
    """Add a receipt's lines, with their discount shares, and its discounts to a session.

    :param session: A session of the receipt's owner.
    :param receipt_id: The stored receipt's id.
    :param user_id: The receipt's owner.
    :param receipt: The parsed receipt.
    """
    shares = allocate_discounts(receipt.lines, receipt.discounts)
    session.add_all(
        ReceiptLine(
            receipt_id=receipt_id,
            user_id=user_id,
            line_no=line.line_no,
            hq_id=line.hq_id,
            name=line.name,
            quantity=line.quantity,
            weight_amount=line.weight_amount,
            weight_unit=line.weight_unit,
            unit_price_cents=line.unit_price_cents,
            amount_cents=line.amount_cents,
            deposit_cents=line.deposit_cents,
            discount_flag=line.discount_flag,
            discount_share_cents=share,
        )
        for line, share in zip(receipt.lines, shares, strict=True)
    )
    session.add_all(
        ReceiptDiscount(
            receipt_id=receipt_id,
            user_id=user_id,
            type=discount.type,
            name=discount.name,
            amount_cents=discount.amount_cents,
        )
        for discount in receipt.discounts
    )


async def replace_lines_and_discounts(
    session: AsyncSession, row: Receipt, receipt: ParsedReceipt
) -> None:
    """Delete a stored receipt's lines and discounts and add those of a parsed receipt.

    :param session: A session of the receipt's owner.
    :param row: The stored receipt.
    :param receipt: The receipt parsed again.
    """
    owner = row.user_id
    await session.execute(
        delete(ReceiptLine).where(ReceiptLine.receipt_id == row.id, ReceiptLine.user_id == owner)
    )
    await session.execute(
        delete(ReceiptDiscount).where(
            ReceiptDiscount.receipt_id == row.id, ReceiptDiscount.user_id == owner
        )
    )
    add_lines_and_discounts(session, row.id, owner, receipt)


async def store_receipt(
    session: AsyncSession, user_id: UUID, fmt: str, receipt: ParsedReceipt, raw: dict[str, Any]
) -> None:
    """Store a new receipt with its lines and discounts.

    :param session: A session of the receipt's owner; the caller commits it.
    :param user_id: The receipt's owner.
    :param fmt: The format id the receipt was parsed with.
    :param receipt: The parsed receipt.
    :param raw: The response it was parsed from, with keys list_item and detail.
    """
    row = Receipt(
        user_id=user_id,
        ah_receipt_id=receipt.ah_receipt_id,
        raw=raw,
        ah_format=fmt,
        **receipt_values(fmt, receipt),
    )
    session.add(row)
    await session.flush()
    add_lines_and_discounts(session, row.id, user_id, receipt)


async def _recent_unreconciled(session: AsyncSession, user_id: UUID) -> bool:
    """Tell whether too many of the user's latest receipts do not add up.

    This looks at the RECENT_RECEIPTS newest stored receipts, whichever sync stored them,
    and is true when more than MAX_UNRECONCILED_SHARE of that number have a difference.
    It catches a format change that later syncs bring in a few receipts at a time.
    """
    diffs = await session.scalars(
        select(Receipt.reconcile_diff_cents)
        .where(Receipt.user_id == user_id)
        .order_by(Receipt.purchased_at.desc(), Receipt.id.desc())
        .limit(RECENT_RECEIPTS)
    )
    unreconciled = sum(1 for diff in diffs if diff)
    return unreconciled > MAX_UNRECONCILED_SHARE * RECENT_RECEIPTS


async def recent_hq_ids(session: AsyncSession, user_id: UUID, now: datetime) -> set[int]:
    """Return the hq ids of the products a user bought within RECENT_PURCHASES.

    :param session: A session of the user.
    :param user_id: The user.
    :param now: The current time.
    :return: The hq ids of the user's own receipt lines.
    """
    rows = await session.execute(
        select(ReceiptLine.hq_id)
        .distinct()
        .join(
            Receipt,
            (Receipt.id == ReceiptLine.receipt_id) & (Receipt.user_id == ReceiptLine.user_id),
        )
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.hq_id.is_not(None),
            Receipt.purchased_at >= now - RECENT_PURCHASES,
        )
    )
    return {hq_id for hq_id in rows.scalars() if hq_id is not None}


async def _unconverted_hq_ids(session: AsyncSession, user_id: UUID) -> list[int]:
    """Return the user's line hq ids that were never sent for conversion.

    These are lines of receipts stored by a sync that stopped before resolving products.
    """
    rows = await session.execute(
        select(ReceiptLine.hq_id)
        .distinct()
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.hq_id.is_not(None),
            HqProduct.hq_id.is_(None),
        )
    )
    return [hq_id for hq_id in rows.scalars() if hq_id is not None]


def _warning_key(text: str) -> tuple[str, str]:
    """Group a parse warning by its text and what it is about.

    "indicators missing on line 3" becomes ("indicators missing", "lines"); a warning about
    the receipt itself, such as "address missing", counts per receipt.
    """
    match = _WARNING_PLACE.match(text)
    if match is None:
        return text, "receipts"
    return match["text"], f"{match['unit']}s"


def _warning_lines(fmt: str, counts: Counter[tuple[str, str]]) -> list[str]:
    return [f"{fmt}: {text} on {n} {unit}" for (text, unit), n in sorted(counts.items())]
