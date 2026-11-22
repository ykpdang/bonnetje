"""Deposits (statiegeld) paid and returned.

A line's deposit_cents is the deposit paid on it. Returned bottles and cans give a voucher
(statiegeldbon) that is handed in at the till; the receipt then lists it as a payment with
method EMBALLAGE. Only receipts in a format that lists payments carry that, so returns are
known from each member's first such receipt on. A voucher that is never handed in, or one
handed in on a receipt without payment details, is not seen.

Receipts excluded from statistics count neither as paid nor as returned, like they do not
count anywhere else (see bonnetje.lines).
"""

from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.periods import AMSTERDAM

RETURN_METHOD = "EMBALLAGE"

_RETURNED = text(
    "select coalesce(sum((payment->>'amount_cents')::bigint), 0)"
    " from receipt r, jsonb_array_elements(r.extras->'payments') payment"
    " where r.user_id in :users and r.purchased_at >= :lower and r.purchased_at < :upper"
    " and not r.excluded"
    " and jsonb_typeof(r.extras->'payments') = 'array'"
    " and payment->>'method' = :method"
).bindparams(bindparam("users", expanding=True))

_PAID = text(
    "select coalesce(sum(l.deposit_cents), 0) from receipt_line l"
    " join receipt r on r.id = l.receipt_id and r.user_id = l.user_id"
    " where r.user_id in :users and r.purchased_at >= :lower and r.purchased_at < :upper"
    " and not r.excluded"
).bindparams(bindparam("users", expanding=True))

_TRACKED_FROM = text(
    "select user_id, min(purchased_at) from receipt"
    " where user_id in :users and extras is not null group by user_id"
).bindparams(bindparam("users", expanding=True))


@dataclass(frozen=True)
class DepositTotals:
    paid_cents: int
    returned_cents: int


async def deposit_totals(
    session: AsyncSession, user_ids: list[UUID], lower: datetime, upper: datetime
) -> DepositTotals:
    """Return the deposits paid and returned on some users' receipts in a time range.

    :param session: A session for the caller.
    :param user_ids: The buyers.
    :param lower: The start, included.
    :param upper: The end, not included.
    :return: The totals.
    """
    params = {"users": user_ids, "lower": lower, "upper": upper}
    paid = await session.scalar(_PAID, params)
    returned = await session.scalar(_RETURNED, {**params, "method": RETURN_METHOD})
    return DepositTotals(int(paid or 0), int(returned or 0))


async def tracked_from(session: AsyncSession, user_ids: list[UUID]) -> dict[UUID, datetime]:
    """Return when each user's first receipt with payment details was.

    :param session: A session for the caller.
    :param user_ids: The buyers.
    :return: The time per user; users without such a receipt are missing.
    """
    rows = await session.execute(_TRACKED_FROM, {"users": user_ids})
    return {user_id: first for user_id, first in rows}


async def deposit_balance(
    session: AsyncSession, user_ids: list[UUID], upper: datetime
) -> tuple[int | None, date | None]:
    """Return the deposit still out: paid minus returned since returns are known.

    Each user counts from their own first receipt with payment details.

    :param session: A session for the caller.
    :param user_ids: The buyers.
    :param upper: The end of the counted time, not included.
    :return: (balance, the first Amsterdam day that counts); (None, None) when no user has
        such a receipt, and (None, that day) when it is not before upper.
    """
    starts = await tracked_from(session, user_ids)
    if not starts:
        return None, None
    since = min(starts.values())
    if since >= upper:
        return None, since.astimezone(AMSTERDAM).date()
    balance = 0
    for user_id, start in starts.items():
        if start < upper:
            totals = await deposit_totals(session, [user_id], start, upper)
            balance += totals.paid_cents - totals.returned_cents
    return balance, since.astimezone(AMSTERDAM).date()
