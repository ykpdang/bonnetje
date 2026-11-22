"""Alternatives from the catalogue, the suggestions a user hid, the basket at today's prices
and the catalogue's state."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.stores import IN_STORE
from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Scope
from bonnetje.config import Settings
from bonnetje.db.models import CatalogueCrawl, CatalogueProduct, HiddenAlternative
from bonnetje.insights.alternatives import (
    WINDOW_DAYS,
    Current,
    Finder,
    cheaper_items,
    healthier_items,
    load_bought,
    load_category_names,
    load_current,
    load_hidden,
    load_shelf,
    price_basket,
    regular_lines,
    wanted_similar,
    year_factor,
)
from bonnetje.insights.matching import Matcher
from bonnetje.lines import load_lines
from bonnetje.periods import AMSTERDAM, amsterdam_range, period_for
from bonnetje.stores import store_statuses, viewer_store
from bonnetje.sync.similar import load_similar, mark_wanted

router = APIRouter()

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
DEFAULT_TOLERANCE = 0.1
# The most suggestions one user can hide.
MAX_HIDDEN = 2000

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
Offset = Annotated[int, Query(ge=0)]


@dataclass(frozen=True)
class _Regular:
    """What the alternatives are found from: the window and the scope's regular products."""

    start: date
    today: date
    lines: dict[int, list[schemas.Line]]
    current: dict[int, Current]
    finder: Finder
    factor: float


async def _regular(
    user_id: UUID, session: AsyncSession, scope: str, settings: Settings
) -> _Regular:
    """Load the window's regular products, their facts, the candidates, what was bought and
    which candidates the viewer's store carries.

    The products whose precise matches depend on AH's similar products are marked as wanted,
    so the worker reads those lists (see bonnetje.sync.similar).

    :raises ApiError: 404 not_found for a household the user is not in.
    """
    now = datetime.now(AMSTERDAM)
    today = now.date()
    start = today - timedelta(days=WINDOW_DAYS - 1)
    user_ids = await resolve_scope(scope, user_id, session)
    lines = await load_lines(session, user_ids, start, today, user_id)
    regular = regular_lines(lines)
    current = await load_current(session, set(regular))
    taxonomies = {facts.taxonomy_id for facts in current.values() if facts.taxonomy_id is not None}
    shelf = await load_shelf(session, taxonomies)
    in_store: dict[int, bool] = {}
    store = await viewer_store(session, user_id, settings)
    if store is not None:
        candidates = {p.webshop_id for found in shelf.candidates.values() for p in found}
        statuses = await store_statuses(session, store.id, candidates)
        in_store = {webshop_id: row.status == IN_STORE for webshop_id, row in statuses.items()}
    finder = Finder(
        shelf=shelf,
        matcher=Matcher(shelf.population, await load_similar(session, regular)),
        bought=await load_bought(session, user_ids),
        hidden=await load_hidden(session, user_id),
        names=await load_category_names(session, taxonomies),
        in_store=in_store,
    )
    await mark_wanted(session, wanted_similar(regular, current, finder), now)
    return _Regular(start, today, regular, current, finder, year_factor(lines, today))


@router.get("/alternatives/cheaper")
async def cheaper(
    request: Request,
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> schemas.CheaperList:
    """Return the scope's regular products that have clearly cheaper alternatives.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user; their store decides which alternatives come last.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param limit: The most items to return.
    :param offset: How many items to skip.
    :return: The items with a precise match first, each part best yearly saving first.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    found = await _regular(user_id, session, scope, await request_settings(request))
    items = cheaper_items(found.lines, found.current, found.finder, found.factor)
    return schemas.CheaperList(
        items=items[offset : offset + limit],
        total=len(items),
        yearly_saving_cents=sum(
            item.alternatives[0].yearly_saving_cents for item in items if item.alternatives
        ),
        window_from=found.start,
        window_to=found.today,
    )


@router.get("/alternatives/healthier")
async def healthier(
    request: Request,
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    tolerance: Annotated[float, Query(ge=0, le=1)] = DEFAULT_TOLERANCE,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> schemas.HealthierList:
    """Return the scope's regular products that have healthier alternatives at a similar price.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user; their store decides which alternatives come last.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param tolerance: How much dearer an alternative may be, as a share of the price.
    :param limit: The most items to return.
    :param offset: How many items to skip.
    :return: The items with a precise match first, each part most yearly spend first.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    found = await _regular(user_id, session, scope, await request_settings(request))
    items = healthier_items(found.lines, found.current, found.finder, found.factor, tolerance)
    return schemas.HealthierList(
        items=items[offset : offset + limit],
        total=len(items),
        tolerance=tolerance,
        window_from=found.start,
        window_to=found.today,
    )


@router.get("/alternatives/hidden")
async def hidden_suggestions(user_id: CurrentUser, session: Db) -> list[schemas.HiddenSuggestion]:
    """Return the suggestions the user hid, most recently hidden first.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The hidden suggestions.
    """
    rows = list(
        await session.scalars(
            select(HiddenAlternative)
            .where(HiddenAlternative.user_id == user_id)
            .order_by(HiddenAlternative.hidden_at.desc(), HiddenAlternative.webshop_id)
        )
    )
    known = await load_current(
        session, {i for row in rows for i in (row.webshop_id, row.alternative_webshop_id)}
    )

    def title(webshop_id: int) -> str | None:
        product = known.get(webshop_id)
        return product.title if product is not None else None

    return [
        schemas.HiddenSuggestion(
            webshop_id=row.webshop_id,
            title=title(row.webshop_id),
            alternative_webshop_id=row.alternative_webshop_id,
            alternative_title=title(row.alternative_webshop_id),
            alternative_image_url=(
                known[row.alternative_webshop_id].image_url
                if row.alternative_webshop_id in known
                else None
            ),
            hidden_at=row.hidden_at,
        )
        for row in rows
    ]


@router.put("/alternatives/hidden/{webshop_id}/{alternative_webshop_id}", status_code=204)
async def hide_suggestion(
    webshop_id: schemas.RowId,
    alternative_webshop_id: schemas.RowId,
    user_id: CurrentUser,
    session: Db,
) -> Response:
    """Stop suggesting a product as an alternative for another, for the user only.

    :param webshop_id: The product bought.
    :param alternative_webshop_id: The suggested alternative.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response; hiding a hidden suggestion again changes nothing.
    :raises ApiError: 422 invalid_request when the two products are the same; 422
        too_many_hidden when the user already hides MAX_HIDDEN other suggestions.
    """
    if webshop_id == alternative_webshop_id:
        raise ApiError(422, "invalid_request", "a product is not its own alternative")
    mine = HiddenAlternative.user_id == user_id
    hidden = await session.scalar(select(func.count()).where(mine))
    already = await session.scalar(
        select(HiddenAlternative.webshop_id).where(
            mine,
            HiddenAlternative.webshop_id == webshop_id,
            HiddenAlternative.alternative_webshop_id == alternative_webshop_id,
        )
    )
    if (hidden or 0) >= MAX_HIDDEN and already is None:
        raise ApiError(422, "too_many_hidden", f"at most {MAX_HIDDEN} suggestions can be hidden")
    await session.execute(
        insert(HiddenAlternative)
        .values(
            user_id=user_id, webshop_id=webshop_id, alternative_webshop_id=alternative_webshop_id
        )
        .on_conflict_do_nothing()
    )
    return Response(status_code=204)


@router.delete("/alternatives/hidden/{webshop_id}/{alternative_webshop_id}", status_code=204)
async def show_suggestion(
    webshop_id: schemas.RowId,
    alternative_webshop_id: schemas.RowId,
    user_id: CurrentUser,
    session: Db,
) -> Response:
    """Suggest a hidden alternative again. Nothing happens if it is not hidden.

    :param webshop_id: The product bought.
    :param alternative_webshop_id: The alternative.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response.
    """
    await session.execute(
        delete(HiddenAlternative).where(
            HiddenAlternative.user_id == user_id,
            HiddenAlternative.webshop_id == webshop_id,
            HiddenAlternative.alternative_webshop_id == alternative_webshop_id,
        )
    )
    return Response(status_code=204)


@router.get("/basket-now")
async def basket_now(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    period: Annotated[Literal["month", "year"], Query()],
    day: Annotated[str, Query(alias="date", pattern=DATE_PATTERN)],
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> schemas.BasketNow:
    """Return what a past period's basket would cost at the latest known shelf prices.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param period: "month" or "year".
    :param day: Any day in the period, YYYY-MM-DD.
    :param limit: The most priced products to return.
    :param offset: How many priced products to skip.
    :return: The basket.
    :raises ApiError: 422 invalid_request when the day does not exist or is out of range;
        404 not_found for a household the user is not in.
    """
    try:
        found = period_for(period, date.fromisoformat(day))
        amsterdam_range(found.start, found.end)
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_request", "date must be a real date in range") from None
    user_ids = await resolve_scope(scope, user_id, session)
    lines = await load_lines(session, user_ids, found.start, found.end, user_id)
    current = await load_current(
        session, {line.webshop_id for line in lines if line.webshop_id is not None}
    )
    priced, uncovered = price_basket(lines, current)
    paid = sum(line.paid_cents for line in priced)
    now = sum(line.now_cents for line in priced)
    missing = sum(line.paid_cents for line in uncovered)
    return schemas.BasketNow(
        period_from=found.start,
        period_to=found.end,
        paid_cents=paid,
        now_cents=now,
        difference_cents=now - paid,
        change=now / paid - 1 if paid > 0 else None,
        coverage=paid / (paid + missing) if paid + missing > 0 else None,
        uncovered_paid_cents=missing,
        lines=priced[offset : offset + limit],
        lines_total=len(priced),
        uncovered=uncovered,
    )


@router.get("/catalogue")
async def catalogue_status(request: Request, session: Db) -> schemas.CatalogueStatus:
    """Return how many products the catalogue holds and how its latest crawl went.

    :param request: The request, for the app settings.
    :param session: A session for the logged-in user.
    :return: The catalogue's state.
    """
    settings = await request_settings(request)
    counts = await session.execute(
        select(
            func.count().filter(CatalogueProduct.gone_at.is_(None)),
            func.count().filter(CatalogueProduct.gone_at.is_not(None)),
        )
    )
    products, gone = counts.one()
    crawl = (
        await session.execute(
            select(CatalogueCrawl).order_by(CatalogueCrawl.started_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    return schemas.CatalogueStatus(
        enabled=settings.catalogue_enabled,
        products=products,
        gone=gone,
        crawl=None
        if crawl is None
        else schemas.CatalogueCrawlStatus(
            started_at=crawl.started_at,
            finished_at=crawl.finished_at,
            requests=crawl.requests,
            products=crawl.products,
            categories_left=len(crawl.todo),
            last_run_at=crawl.last_run_at,
            last_error=crawl.last_error,
            failed=[schemas.CatalogueFailure(**item) for item in crawl.failed],
        ),
    )
