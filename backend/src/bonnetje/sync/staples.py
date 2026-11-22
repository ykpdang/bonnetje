"""Keeping the current offers on staples fresh during the daily sync.

AH's offers change every week, and a member's own offers show only in a fetch with that
member's token. The daily sync therefore fetches again the staples (see
bonnetje.insights.offers) of the user and of their households that this user has not fetched
within STAPLE_REFRESH, judged per user from personal_check: a fetch by a household member does
not count. Each fetch records the prices for everyone and the user's own offers, as any
product fetch does (see resolve_products).

A product AH no longer returns is tried again only after GONE_REFRESH, and a product the user
has set aside as unparsable is skipped, so neither takes slots from live staples.

Cost: one request per PRODUCT_BATCH (25) products, at the AH client's request rate. At most
MAX_STAPLES products are fetched per sync, least recently checked first, so a sync sends at
most 8 such requests. A batch that AH's answer fails as a whole is fetched again one product
at a time, so a sync whose batches are all rejected sends at most MAX_STAPLES plus 8
requests. The rest wait for the next day. A user with 100 staples costs about 4 requests a
day, minus the products the sync fetched already because they were on new receipts or due
for their weekly fetch.
"""

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import Text, and_, cast, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient
from bonnetje.ah.formats import CURRENT_PRODUCT_FORMAT, product_parsed_with
from bonnetje.ah.parse import AHFormatError
from bonnetje.db.models import (
    AhUnparsed,
    HouseholdMember,
    HqProduct,
    PersonalCheck,
    Product,
)
from bonnetje.insights.offers import staple_products
from bonnetje.periods import AMSTERDAM
from bonnetje.sync.products import PRODUCT_BATCH, ResolveStats, resolve_products

log = logging.getLogger(__name__)

# A day, less a margin: the daily sync does not start at the same minute every day, and a
# product fetched by yesterday's sync must still count as due.
STAPLE_REFRESH = timedelta(hours=20)
# A check that stored nothing (the product is gone, or its response did not match) is not
# repeated every day.
GONE_REFRESH = timedelta(days=7)
MAX_STAPLES = 8 * PRODUCT_BATCH


async def _household_user_ids(session: AsyncSession, user_id: UUID) -> list[UUID]:
    """Return the user and everyone who shares a household with them."""
    households = select(HouseholdMember.household_id).where(HouseholdMember.user_id == user_id)
    members = await session.scalars(
        select(HouseholdMember.user_id).where(HouseholdMember.household_id.in_(households))
    )
    return [user_id, *{member for member in members if member != user_id}]


async def stale_staples(session: AsyncSession, user_id: UUID, now: datetime) -> list[int]:
    """Return the staples to fetch again for the user.

    A staple is due when the user has not fetched it within STAPLE_REFRESH, or within
    GONE_REFRESH when that fetch stored nothing. A product stored in an older format counts
    as due too, unless its last check stored nothing. Products the user has set aside as
    unparsable are left out.

    :param session: A session of the user; receipt lines have row-level security.
    :param user_id: The syncing user; the staples of their households count too.
    :param now: The current time.
    :return: Up to MAX_STAPLES webshop ids, least recently checked first.
    """
    user_ids = await _household_user_ids(session, user_id)
    staples = await staple_products(session, user_ids, now.astimezone(AMSTERDAM).date())
    if not staples:
        return []
    quarantined = exists().where(
        AhUnparsed.user_id == user_id,
        AhUnparsed.kind == "product",
        AhUnparsed.ah_id == cast(Product.webshop_id, Text),
        AhUnparsed.resolved_at.is_(None),
        AhUnparsed.ah_format == CURRENT_PRODUCT_FORMAT,
        AhUnparsed.parsed_with == product_parsed_with(CURRENT_PRODUCT_FORMAT),
    )
    stored_nothing = Product.fetched_at < PersonalCheck.checked_at
    rows = await session.scalars(
        select(Product.webshop_id)
        .outerjoin(
            PersonalCheck,
            and_(PersonalCheck.webshop_id == Product.webshop_id, PersonalCheck.user_id == user_id),
        )
        .where(
            Product.webshop_id.in_(list(staples)),
            ~quarantined,
            or_(
                PersonalCheck.checked_at.is_(None),
                and_(~stored_nothing, PersonalCheck.checked_at < now - STAPLE_REFRESH),
                and_(stored_nothing, PersonalCheck.checked_at < now - GONE_REFRESH),
                and_(~stored_nothing, Product.ah_format.is_distinct_from(CURRENT_PRODUCT_FORMAT)),
            ),
        )
        .order_by(PersonalCheck.checked_at.asc().nulls_first(), Product.webshop_id)
        .limit(MAX_STAPLES)
    )
    return list(rows)


async def refresh_staple_offers(
    session: AsyncSession, client: AHClient, user_id: UUID, now: datetime
) -> ResolveStats:
    """Fetch the stale staples again, which records their current offers.

    Run this inside a user session for user_id, with that account's client.

    :param session: A session of the syncing user.
    :param client: A client with the syncing account's token.
    :param user_id: The syncing user.
    :param now: The current time.
    A batch that resolve_products rejects as a whole (too many products with another hqId or
    failing validation) does not stop the refresh: its products are fetched one by one
    instead, so the good ones are stored and checked, and a bad one is quarantined or, when
    its hqId is another, left unlinked. Each batch runs in a savepoint of its own, so a
    rejected batch undoes only itself.

    :return: What resolve_products did, summed over the batches; no requests when no staple
        is due.
    :raises AHError: If AH cannot be reached or answers with an error.
    """
    stale = await stale_staples(session, user_id, now)
    total = ResolveStats(0, 0, 0, 0)
    for start in range(0, len(stale), PRODUCT_BATCH):
        batch = stale[start : start + PRODUCT_BATCH]
        total = _sum(total, await _refresh_batch(session, client, user_id, batch, now))
    return total


async def _refresh_batch(
    session: AsyncSession, client: AHClient, user_id: UUID, batch: Sequence[int], now: datetime
) -> ResolveStats:
    try:
        async with session.begin_nested():
            return await _resolve(session, client, user_id, batch, now)
    except AHFormatError as error:
        log.warning("staple batch of user %s rejected, fetching one by one: %s", user_id, error)
    total = ResolveStats(0, 0, 0, 0)
    for webshop_id in batch:
        try:
            async with session.begin_nested():
                stats = await _resolve(session, client, user_id, [webshop_id], now)
        except AHFormatError as error:
            log.warning("staple %s of user %s skipped: %s", webshop_id, user_id, error)
            continue
        total = _sum(total, stats)
    return total


async def _resolve(
    session: AsyncSession,
    client: AHClient,
    user_id: UUID,
    webshop_ids: Sequence[int],
    now: datetime,
) -> ResolveStats:
    hq_ids = await session.scalars(
        select(HqProduct.hq_id).where(HqProduct.webshop_id.in_(webshop_ids))
    )
    return await resolve_products(
        session,
        client,
        user_id,
        list(hq_ids),
        now,
        refetch_after=STAPLE_REFRESH,
        forced=webshop_ids,
    )


def _sum(first: ResolveStats, second: ResolveStats) -> ResolveStats:
    return ResolveStats(
        first.converted + second.converted,
        first.fetched + second.fetched,
        first.hq_mismatch + second.hq_mismatch,
        first.quarantined + second.quarantined,
        first.warnings + second.warnings,
        first.requests + second.requests,
    )
