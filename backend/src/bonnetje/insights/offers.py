"""Current offers on the products a scope buys regularly (its staples).

A staple is a product bought on at least MIN_DAYS different days of the last WINDOW_DAYS,
as for the alternatives (see bonnetje.insights.alternatives); staple_products finds them in
one query.

An offer counts when AH showed it within OFFER_AGE. AH sends no end date for an offer.
The viewer's own offer (Bonus Premium or another personal offer) comes from the newest row
of personal_price; it wins over an offer for everyone, which comes from the product's latest
fetch and must be a NATIONAL one. AHONLINE offers are for online orders only and are left out.
A fetch with no own offer on a product whose newest row holds one records a row without an
offer (see record_personal_prices), which ends the own offer; the shared offer counts again.
An own offer that ended after the last fetch still counts until OFFER_AGE has passed.

Offers are ordered by how much they take off, then by how often the product was bought.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.schemas import StapleOfferKind
from bonnetje.db.models import HqProduct, PersonalPrice, Product, Receipt, ReceiptLine
from bonnetje.insights.alternatives import MIN_DAYS, WINDOW_DAYS
from bonnetje.lines import counted
from bonnetje.periods import AMSTERDAM, amsterdam_range

OFFER_AGE = timedelta(days=7)
NATIONAL = "NATIONAL"
PREMIUM_MARKER = "PREMIUM"


async def staple_products(
    session: AsyncSession, user_ids: list[UUID], today: date
) -> dict[int, int]:
    """Return the products some users bought on at least MIN_DAYS days of the window.

    The window is the WINDOW_DAYS Amsterdam days up to and including today. Only lines whose
    product is known count, as for regular_lines.

    :param session: A session for the viewer; receipt lines have row-level security.
    :param user_ids: The buyers, from resolve_scope.
    :param today: The window's last day.
    :return: The number of days each product was bought on, by webshop id.
    """
    lower, upper = amsterdam_range(today - timedelta(days=WINDOW_DAYS - 1), today)
    day = func.date(func.timezone(AMSTERDAM.key, Receipt.purchased_at))
    days = func.count(func.distinct(day))
    rows = await session.execute(
        select(Product.webshop_id, days)
        .select_from(ReceiptLine)
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .join(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .join(Product, Product.webshop_id == HqProduct.webshop_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            Receipt.purchased_at >= lower,
            Receipt.purchased_at < upper,
            counted(),
        )
        .group_by(Product.webshop_id)
        .having(days >= MIN_DAYS)
    )
    return {webshop_id: count for webshop_id, count in rows}


def _text(offer: dict[str, Any], name: str) -> str | None:
    value = offer.get(name)
    return value if isinstance(value, str) and value else None


def _number(offer: dict[str, Any], name: str) -> float | None:
    value = offer.get(name)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def offer_share(
    offer: dict[str, Any], was_cents: int | None, now_cents: int | None
) -> float | None:
    """Return the share of the price an offer takes off, as far as it can be told.

    :param offer: The stored offer summary (see offer_json in bonnetje.sync.products).
    :param was_cents: The regular shelf price.
    :param now_cents: The price with the offer.
    :return: A share from 0 to 1: from the two prices when the offer lowers the price, else
        from its percentage, its "x for a price" or its free items; None when unknown.
    """
    if was_cents and now_cents is not None and 0 <= now_cents < was_cents:
        return 1 - now_cents / was_cents
    percentage = _number(offer, "percentage")
    if percentage is not None and 0 < percentage <= 100:
        return percentage / 100
    count, price, free = (
        _number(offer, "count"),
        _number(offer, "price_cents"),
        _number(offer, "free_count"),
    )
    if offer.get("mechanism") == "X_FOR_Y" and count and price is not None and was_cents:
        share = 1 - price / (count * was_cents)
        return share if 0 < share < 1 else None
    if count and free:
        return free / (count + free)
    return None


@dataclass(frozen=True)
class _Seen:
    kind: StapleOfferKind
    offer: dict[str, Any]
    now_cents: int | None
    seen_at: datetime


def _personal_kind(offer: dict[str, Any]) -> StapleOfferKind:
    markers = (_text(offer, "theme"), _text(offer, "kind"), _text(offer, "title"))
    premium = any(m is not None and PREMIUM_MARKER in m.upper() for m in markers)
    return "premium" if premium else "personal"


async def _own_offers(
    session: AsyncSession, viewer_id: UUID, webshop_ids: list[int], since: datetime
) -> dict[int, _Seen]:
    newest = (
        select(PersonalPrice)
        .where(
            PersonalPrice.user_id == viewer_id,
            PersonalPrice.webshop_id.in_(webshop_ids),
            PersonalPrice.observed_at >= since,
        )
        .order_by(PersonalPrice.webshop_id, PersonalPrice.observed_at.desc())
        .ext(distinct_on(PersonalPrice.webshop_id))
    )
    found: dict[int, _Seen] = {}
    for row in await session.scalars(newest):
        if isinstance(row.offer, dict):
            found[row.webshop_id] = _Seen(
                _personal_kind(row.offer), row.offer, row.now_cents, row.observed_at
            )
    return found


async def staple_offers(
    session: AsyncSession, viewer_id: UUID, user_ids: list[UUID], now: datetime
) -> tuple[list[schemas.StapleOffer], int]:
    """Return the current offers on a scope's staples, for the viewer.

    This is the function a weekly summary can call, inside a session of the viewer.

    :param session: A session for the viewer; receipt lines and personal_price have
        row-level security.
    :param viewer_id: The user whose own offers count.
    :param user_ids: The buyers whose staples count, from resolve_scope.
    :param now: The current time, timezone-aware.
    :return: The offers, biggest first, and the number of staples looked at.
    """
    staples = await staple_products(session, user_ids, now.astimezone(AMSTERDAM).date())
    if not staples:
        return [], 0
    since = now - OFFER_AGE
    ids = list(staples)
    own = await _own_offers(session, viewer_id, ids, since)
    products = {
        product.webshop_id: product
        for product in await session.scalars(select(Product).where(Product.webshop_id.in_(ids)))
    }
    ranked: list[tuple[float, schemas.StapleOffer]] = []
    for webshop_id, product in products.items():
        seen = own.get(webshop_id)
        if (
            seen is None
            and product.fetched_at >= since
            and isinstance(product.offer, dict)
            and product.offer.get("kind") == NATIONAL
        ):
            seen = _Seen("bonus", product.offer, product.now_cents, product.fetched_at)
        if seen is None:
            continue
        share = offer_share(seen.offer, product.was_cents, seen.now_cents)
        ranked.append(
            (
                share if share is not None else -1.0,
                schemas.StapleOffer(
                    webshop_id=webshop_id,
                    title=product.title,
                    image_url=product.image_url,
                    sales_unit_size=product.sales_unit_size,
                    kind=seen.kind,
                    label=_text(seen.offer, "description") or _text(seen.offer, "title"),
                    offer_title=_text(seen.offer, "title"),
                    mechanism=_text(seen.offer, "mechanism"),
                    share=share,
                    was_cents=product.was_cents,
                    now_cents=seen.now_cents,
                    seen_at=seen.seen_at,
                    days_bought=staples[webshop_id],
                ),
            )
        )
    ranked.sort(key=lambda pair: (-pair[0], -pair[1].days_bought, pair[1].title))
    return [offer for _, offer in ranked], len(staples)
