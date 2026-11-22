"""Personal inflation, deposits, the year review, bonus savings and offers on staples,
worked out on each request."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Days, Scope
from bonnetje.insights.deposits import deposit_balance, deposit_totals, tracked_from
from bonnetje.insights.inflation import basket_change, windows
from bonnetje.insights.offers import staple_offers
from bonnetje.insights.savings import previous_year, savings
from bonnetje.insights.year import year_review
from bonnetje.lines import load_lines, load_receipts
from bonnetje.periods import AMSTERDAM, amsterdam_range

router = APIRouter()

MIN_YEAR = 2000
MAX_YEAR = 9998
DEFAULT_OFFERS = 20
MAX_OFFERS = 100


@router.get("/inflation")
async def inflation(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    period: Annotated[Literal["month", "year"], Query()],
    day: Annotated[str, Query(alias="date", pattern=DATE_PATTERN)],
) -> schemas.Inflation | None:
    """Return how much the products the scope bought now and a year earlier changed in price.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param period: "month" or "year"; the last 3 months of the period, up to today
        for one still going on, are compared with the same days a year earlier.
    :param day: Any day in the period, YYYY-MM-DD.
    :return: The basket's change; None when the period has not started or the basket is
        too small.
    :raises ApiError: 422 invalid_request when the day does not exist or is out of range;
        404 not_found for a household the user is not in.
    """
    today = datetime.now(AMSTERDAM).date()
    try:
        found = windows(period, date.fromisoformat(day), today)
        if found is not None:
            amsterdam_range(found[1][0], found[0][1])
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_request", "date must be a real date in range") from None
    user_ids = await resolve_scope(scope, user_id, session)
    if found is None:
        return None
    (current_from, current_to), (base_from, base_to) = found
    base = await load_lines(session, user_ids, base_from, base_to, user_id)
    if not base:
        return None
    current = await load_lines(session, user_ids, current_from, current_to, user_id)
    result = basket_change(base, current)
    if result is None:
        return None
    return schemas.Inflation(
        change=result.change,
        current_from=current_from,
        current_to=current_to,
        base_from=base_from,
        base_to=base_to,
        products=result.products,
        coverage=result.coverage,
        contributors=result.contributors,
    )


@router.get("/deposits")
async def deposits(user_id: CurrentUser, session: Db, scope: Scope, days: Days) -> schemas.Deposits:
    """Return the deposits paid and returned on some days, and the deposit still out.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param days: The from and to days.
    :return: The deposits; the balance runs up to the last day.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    lower, upper = amsterdam_range(days.start, days.end)
    totals = await deposit_totals(session, user_ids, lower, upper)
    balance, since = await deposit_balance(session, user_ids, upper)
    return schemas.Deposits(
        paid_cents=totals.paid_cents,
        returned_cents=totals.returned_cents,
        balance_cents=balance,
        tracked_since=since,
    )


@router.get("/year-review")
async def get_year_review(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    year: Annotated[int, Query(ge=MIN_YEAR, le=MAX_YEAR)],
) -> schemas.YearReview:
    """Return a summary of the scope's spending in a calendar year.

    :param user_id: The logged-in user; their groups and overrides apply.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param year: The year.
    :return: The review.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    start, end = date(year, 1, 1), date(year, 12, 31)
    lines = await load_lines(session, user_ids, start, end, user_id)
    receipts = await load_receipts(session, user_ids, start, end)
    previous = await load_receipts(session, user_ids, date(year - 1, 1, 1), date(year - 1, 12, 31))
    lower, upper = amsterdam_range(start, end)
    starts = await tracked_from(session, user_ids)
    returned = None
    if any(first < upper for first in starts.values()):
        returned = (await deposit_totals(session, user_ids, lower, upper)).returned_cents
    return year_review(year, lines, receipts, previous, returned)


@router.get("/savings")
async def get_savings(
    user_id: CurrentUser, session: Db, scope: Scope, days: Days
) -> schemas.Savings:
    """Return what Bonus, Bonus Box, Premium and other discounts saved on some days.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param days: The from and to days.
    :return: The savings per kind, the top products, and the same days a year earlier.
    :raises ApiError: 422 invalid_request when the days a year earlier are out of range;
        404 not_found for a household the user is not in.
    """
    try:
        amsterdam_range(*previous_year(days.start, days.end))
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_request", "from and to are out of range") from None
    user_ids = await resolve_scope(scope, user_id, session)
    return await savings(session, user_ids, days.start, days.end)


@router.get("/offers")
async def get_offers(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    limit: Annotated[int, Query(ge=1, le=MAX_OFFERS)] = DEFAULT_OFFERS,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.StapleOffers:
    """Return the current offers on the products the scope buys regularly.

    :param user_id: The logged-in user; only their own personal offers count.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param limit: The most offers to return.
    :param offset: How many offers to skip.
    :return: The offers, biggest first.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    offers, staples = await staple_offers(session, user_id, user_ids, datetime.now(UTC))
    return schemas.StapleOffers(
        items=offers[offset : offset + limit], total=len(offers), staples=staples
    )
