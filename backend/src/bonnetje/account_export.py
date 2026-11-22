"""Everything a user owns, as a ZIP of JSON files and a CSV, built while it is sent.

Only the user's own rows go in, plus the budgets of the user's households: a household budget
belongs to the household, and every member can see and change it, so it is part of what the
user has. Their receipts are never mixed with a household member's, a household appears with
its member count and not its members, and secrets (the AH tokens and the notification URLs)
are left out. The ZIP is written to a sink that hands its bytes on as soon as they exist, and
receipts and personal prices are read in batches of BATCH, each in its own short transaction,
so the memory use does not grow with the number of rows. The export is therefore not one
snapshot: a sync that runs during it can add receipts to it.
"""

import io
import json
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.db.engine import user_session
from bonnetje.db.models import (
    AhAccount,
    AppUser,
    Budget,
    CategoryGroup,
    CategoryGroupMember,
    HiddenAlternative,
    Household,
    HouseholdMember,
    LineOverride,
    NotificationSetting,
    NotificationTarget,
    OverviewLayout,
    PersonalPrice,
    Receipt,
    ReceiptDiscount,
    ReceiptLine,
    UserStore,
)
from bonnetje.export import lines_to_csv
from bonnetje.lines import load_lines, load_tags
from bonnetje.periods import AMSTERDAM, Period, period_for

BATCH = 200
CSV_BOM = "﻿"

type Entry = Callable[[UUID], AsyncIterator[str]]


class _Sink(io.RawIOBase):
    """A write-only file that keeps what was written until drain takes it.

    It knows its position but cannot seek, so zipfile writes each entry's sizes after the
    entry instead of going back to patch its header.
    """

    def __init__(self) -> None:
        self._chunks: list[bytes] = []
        self._position = 0

    def writable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def write(self, data: Any) -> int:
        chunk = bytes(data)
        self._chunks.append(chunk)
        self._position += len(chunk)
        return len(chunk)

    def drain(self) -> bytes:
        data = b"".join(self._chunks)
        self._chunks.clear()
        return data


def _default(value: Any) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"cannot write {type(value).__name__} as JSON")


def _dumps(value: Any) -> str:
    return json.dumps(value, default=_default, ensure_ascii=False)


async def _read[T](user_id: UUID, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    async with user_session(user_id) as session:
        return await work(session)


async def _one_document(user_id: UUID, build: Callable[[AsyncSession], Awaitable[Any]]) -> str:
    return _dumps(await _read(user_id, build)) + "\n"


async def _account(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> dict[str, Any]:
        user = await session.get(AppUser, user_id)
        account = await session.get(AhAccount, user_id)
        store = await session.get(UserStore, user_id)
        return {
            "id": user_id,
            "username": user.username if user else None,
            "email": user.email if user else None,
            "display_name": user.display_name if user else None,
            "oidc_issuer": user.oidc_issuer if user else None,
            "oidc_subject": user.oidc_subject if user else None,
            "created_at": user.created_at if user else None,
            "exported_at": datetime.now(AMSTERDAM),
            "ah_account": None
            if account is None
            else {
                "status": account.status,
                "platform": account.platform,
                "member_id": account.member_id,
                "last_sync_at": account.last_sync_at,
                "last_sync_error": account.last_sync_error,
                "last_sync_warning": account.last_sync_warning,
            },
            "my_store_id": store.store_id if store is not None else None,
        }

    yield await _one_document(user_id, build)


def _receipt_json(receipt: Receipt) -> dict[str, Any]:
    return {
        "id": receipt.id,
        "ah_receipt_id": receipt.ah_receipt_id,
        "purchased_at": receipt.purchased_at,
        "store": receipt.store,
        "store_type": receipt.store_type,
        "total_cents": receipt.total_cents,
        "discount_total_cents": receipt.discount_total_cents,
        "ah_discount_total_cents": receipt.ah_discount_total_cents,
        "stamps_cents": receipt.stamps_cents,
        "change_cents": receipt.change_cents,
        "vat_cents": receipt.vat_cents,
        "extras": receipt.extras,
        "excluded": receipt.excluded,
    }


def _line_json(line: ReceiptLine) -> dict[str, Any]:
    return {
        "line_no": line.line_no,
        "hq_id": line.hq_id,
        "name": line.name,
        "quantity": line.quantity,
        "weight_amount": line.weight_amount,
        "weight_unit": line.weight_unit,
        "unit_price_cents": line.unit_price_cents,
        "amount_cents": line.amount_cents,
        "deposit_cents": line.deposit_cents,
        "discount_flag": line.discount_flag,
        "discount_share_cents": line.discount_share_cents,
    }


def _discount_json(discount: ReceiptDiscount) -> dict[str, Any]:
    return {"type": discount.type, "name": discount.name, "amount_cents": discount.amount_cents}


async def _receipt_batch(user_id: UUID, after: int) -> list[dict[str, Any]]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        receipts = list(
            await session.scalars(
                select(Receipt)
                .where(Receipt.user_id == user_id, Receipt.id > after)
                .order_by(Receipt.id)
                .limit(BATCH)
            )
        )
        ids = [receipt.id for receipt in receipts]
        lines = await session.scalars(
            select(ReceiptLine)
            .where(ReceiptLine.user_id == user_id, ReceiptLine.receipt_id.in_(ids))
            .order_by(ReceiptLine.receipt_id, ReceiptLine.line_no, ReceiptLine.id)
        )
        discounts = await session.scalars(
            select(ReceiptDiscount)
            .where(ReceiptDiscount.user_id == user_id, ReceiptDiscount.receipt_id.in_(ids))
            .order_by(ReceiptDiscount.receipt_id, ReceiptDiscount.id)
        )
        tags = await load_tags(session, ids)
        found: dict[int, dict[str, Any]] = {
            receipt.id: {
                **_receipt_json(receipt),
                "tags": tags.get(receipt.id, []),
                "lines": [],
                "discounts": [],
            }
            for receipt in receipts
        }
        for line in lines:
            found[line.receipt_id]["lines"].append(_line_json(line))
        for discount in discounts:
            found[discount.receipt_id]["discounts"].append(_discount_json(discount))
        return list(found.values())

    return await _read(user_id, build)


async def _receipts(user_id: UUID) -> AsyncIterator[str]:
    yield "["
    after = 0
    first = True
    while True:
        batch = await _receipt_batch(user_id, after)
        if not batch:
            break
        after = batch[-1]["id"]
        for receipt in batch:
            yield ("\n" if first else ",\n") + _dumps(receipt)
            first = False
    yield "\n]\n"


async def _personal_price_batch(
    user_id: UUID, after: tuple[datetime, int] | None
) -> list[dict[str, Any]]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        query = select(PersonalPrice).where(PersonalPrice.user_id == user_id)
        if after is not None:
            query = query.where(
                tuple_(PersonalPrice.observed_at, PersonalPrice.webshop_id) > tuple_(*after)
            )
        rows = await session.scalars(
            query.order_by(PersonalPrice.observed_at, PersonalPrice.webshop_id).limit(BATCH)
        )
        return [
            {
                "webshop_id": row.webshop_id,
                "observed_at": row.observed_at,
                "now_cents": row.now_cents,
                "offer": row.offer,
            }
            for row in rows
        ]

    return await _read(user_id, build)


async def _personal_prices(user_id: UUID) -> AsyncIterator[str]:
    yield "["
    after: tuple[datetime, int] | None = None
    first = True
    while True:
        batch = await _personal_price_batch(user_id, after)
        if not batch:
            break
        after = (batch[-1]["observed_at"], batch[-1]["webshop_id"])
        for row in batch:
            yield ("\n" if first else ",\n") + _dumps(row)
            first = False
    yield "\n]\n"


async def _groups(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        groups = await session.scalars(
            select(CategoryGroup)
            .where(CategoryGroup.user_id == user_id)
            .order_by(CategoryGroup.name, CategoryGroup.id)
        )
        members = await session.execute(
            select(CategoryGroupMember.group_id, CategoryGroupMember.taxonomy_id)
            .where(CategoryGroupMember.user_id == user_id)
            .order_by(CategoryGroupMember.taxonomy_id)
        )
        taxonomy: dict[UUID, list[int]] = {}
        for group_id, taxonomy_id in members:
            taxonomy.setdefault(group_id, []).append(taxonomy_id)
        return [
            {
                "id": group.id,
                "name": group.name,
                "color": group.color,
                "taxonomy_ids": taxonomy.get(group.id, []),
            }
            for group in groups
        ]

    yield await _one_document(user_id, build)


async def _overrides(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        rows = await session.scalars(
            select(LineOverride).where(LineOverride.user_id == user_id).order_by(LineOverride.hq_id)
        )
        return [
            {
                "hq_id": row.hq_id,
                "category_group_id": row.category_group_id,
                "taxonomy_id": row.taxonomy_id,
            }
            for row in rows
        ]

    yield await _one_document(user_id, build)


async def _hidden_alternatives(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        rows = await session.scalars(
            select(HiddenAlternative)
            .where(HiddenAlternative.user_id == user_id)
            .order_by(HiddenAlternative.webshop_id, HiddenAlternative.alternative_webshop_id)
        )
        return [
            {
                "webshop_id": row.webshop_id,
                "alternative_webshop_id": row.alternative_webshop_id,
                "hidden_at": row.hidden_at,
            }
            for row in rows
        ]

    yield await _one_document(user_id, build)


async def _overview_layout(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> dict[str, Any] | None:
        row = await session.get(OverviewLayout, user_id)
        return None if row is None else {"layout": row.layout, "updated_at": row.updated_at}

    yield await _one_document(user_id, build)


async def _budgets(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        mine = select(HouseholdMember.household_id).where(HouseholdMember.user_id == user_id)
        rows = await session.scalars(
            select(Budget)
            .where((Budget.user_id == user_id) | Budget.household_id.in_(mine))
            .order_by(Budget.id)
        )
        return [
            {
                "scope": "me" if row.household_id is None else f"household:{row.household_id}",
                "category_key": row.category_key,
                "amount_cents": row.amount_cents,
                "updated_at": row.updated_at,
            }
            for row in rows
        ]

    yield await _one_document(user_id, build)


async def _households(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> list[dict[str, Any]]:
        counts = (
            select(HouseholdMember.household_id, func.count().label("members"))
            .group_by(HouseholdMember.household_id)
            .subquery()
        )
        rows = await session.execute(
            select(
                Household.id,
                Household.name,
                Household.created_at,
                HouseholdMember.role,
                HouseholdMember.joined_at,
                counts.c.members,
            )
            .join(HouseholdMember, HouseholdMember.household_id == Household.id)
            .join(counts, counts.c.household_id == Household.id)
            .where(HouseholdMember.user_id == user_id)
            .order_by(Household.name, Household.id)
        )
        return [
            {
                "id": row.id,
                "name": row.name,
                "role": row.role,
                "created_at": row.created_at,
                "joined_at": row.joined_at,
                "member_count": row.members,
            }
            for row in rows
        ]

    yield await _one_document(user_id, build)


async def _notifications(user_id: UUID) -> AsyncIterator[str]:
    async def build(session: AsyncSession) -> dict[str, Any]:
        setting = await session.get(NotificationSetting, user_id)
        targets = await session.scalars(
            select(NotificationTarget)
            .where(NotificationTarget.user_id == user_id)
            .order_by(NotificationTarget.created_at, NotificationTarget.id)
        )
        return {
            "settings": None
            if setting is None
            else {
                "notify_relink": setting.notify_relink,
                "notify_sync_failing": setting.notify_sync_failing,
                "weekly_enabled": setting.weekly_enabled,
                "monthly_enabled": setting.monthly_enabled,
                "weekly_weekday": setting.weekly_weekday,
                "summary_hour": setting.summary_hour,
            },
            "targets": [
                {"id": target.id, "kind": target.kind, "created_at": target.created_at}
                for target in targets
            ],
        }

    yield await _one_document(user_id, build)


async def _csv_month(session: AsyncSession, user_id: UUID, month: Period, header: bool) -> str:
    lines = await load_lines(
        session, [user_id], month.start, month.end, user_id, include_excluded=True
    )
    return lines_to_csv(lines, None, header=header)


async def _month_lines(user_id: UUID, first: date, today: date) -> AsyncIterator[str]:
    month = period_for("month", first)
    header = True
    while month.start <= today:
        yield await _read(user_id, partial(_csv_month, user_id=user_id, month=month, header=header))
        header = False
        month = period_for("month", month.end + timedelta(days=1))


async def _csv(user_id: UUID) -> AsyncIterator[str]:
    async def first_day(session: AsyncSession) -> date | None:
        at = await session.scalar(
            select(func.min(Receipt.purchased_at)).where(Receipt.user_id == user_id)
        )
        return at.astimezone(AMSTERDAM).date() if at is not None else None

    first = await _read(user_id, first_day)
    yield CSV_BOM
    today = datetime.now(AMSTERDAM).date()
    if first is None:
        yield lines_to_csv([], None)
        return
    async for text in _month_lines(user_id, first, today):
        yield text


ENTRIES: list[tuple[str, Entry]] = [
    ("account.json", _account),
    ("receipts.json", _receipts),
    ("personal_prices.json", _personal_prices),
    ("groups.json", _groups),
    ("overrides.json", _overrides),
    ("hidden_alternatives.json", _hidden_alternatives),
    ("budgets.json", _budgets),
    ("households.json", _households),
    ("notifications.json", _notifications),
    ("overview_layout.json", _overview_layout),
    ("lines.csv", _csv),
]


async def stream_export(user_id: UUID) -> AsyncIterator[bytes]:
    """Build the user's export ZIP and hand it on piece by piece.

    The files are account.json, receipts.json (each receipt with its tags, lines and
    discounts), personal_prices.json (the user's own offers as seen at each fetch, with a row
    without an offer when one ended), groups.json, overrides.json, hidden_alternatives.json
    (the alternative suggestions the user hid), budgets.json (personal
    budgets and those of the user's households), households.json, notifications.json (settings
    and the kind of each target, not its URL), overview_layout.json (the widgets of the user's
    overview, null when none was saved) and lines.csv (every line, as the CSV export
    writes it, for all days). The raw AH responses, tokens and notification URLs are not
    included.

    :param user_id: The user whose data to export.
    :return: The ZIP's bytes, in pieces.
    """
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, produce in ENTRIES:
            with archive.open(name, "w", force_zip64=True) as entry:
                async for text in produce(user_id):
                    entry.write(text.encode("utf-8"))
                    data = sink.drain()
                    if data:
                        yield data
            data = sink.drain()
            if data:
                yield data
    yield sink.drain()
