"""GET /api/products: every product on a scope's receipts, with search and filters.

GET /api/catalogue/products lists AH's whole range the same way.
"""

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Scope, day_range
from bonnetje.product_list import (
    CatalogueSort,
    ProductFilters,
    ProductSort,
    list_catalogue,
    list_products,
)
from bonnetje.stores import viewer_store

router = APIRouter()

# No AH store has this id, so a list limited to it is empty.
NO_STORE = 0

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_QUERY = 200
GROUP_KEY = re.compile(
    r"^(unknown|ah:[0-9]{1,18}|group:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
    r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)


async def _store_filter(
    request: Request, session: AsyncSession, user_id: UUID, wanted: bool
) -> int | None:
    """Return the store whose range the list is limited to, when the viewer asked for it.

    :return: The viewer's store, NO_STORE when they asked but chose none (or "my store" is
        off), or None when they did not ask.
    """
    if not wanted:
        return None
    store = await viewer_store(session, user_id, await request_settings(request))
    return store.id if store is not None else NO_STORE


@router.get("/products")
async def products(
    request: Request,
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    q: Annotated[str, Query(max_length=MAX_QUERY)] = "",
    taxonomy_id: Annotated[int | None, Query(ge=1, le=schemas.BIGINT_MAX)] = None,
    group: Annotated[str | None, Query(description="A category list key")] = None,
    from_: Annotated[str | None, Query(alias="from", pattern=DATE_PATTERN)] = None,
    to: Annotated[str | None, Query(pattern=DATE_PATTERN)] = None,
    sort: Annotated[ProductSort, Query()] = "spent",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=schemas.BIGINT_MAX)] = 0,
    in_store: bool = False,
) -> schemas.ProductList:
    """Return the products the scope bought, one page at a time.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user; their groups, overrides and store apply.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param q: Words that must each appear in the title, brand or a receipt text,
        ignoring case and accents.
    :param taxonomy_id: An AH category; products in it or below it are listed.
    :param group: A key of the category list: "group:<uuid>", "ah:<id>" or "unknown".
    :param from_: The first day, YYYY-MM-DD; give it with to, or neither for all time.
    :param to: The last day, YYYY-MM-DD, included.
    :param sort: "spent", "times", "last" or "name".
    :param limit: The most products to return.
    :param offset: How many products to skip.
    :param in_store: Only products the viewer's store carries, as AH last said; none when the
        viewer chose no store.
    :return: The page and the number of products that match.
    :raises ApiError: 422 invalid_request for a malformed group, only one of from and to,
        or a bad range; 404 not_found for a household the user is not in.
    """
    if group is not None and not GROUP_KEY.match(group):
        raise ApiError(422, "invalid_request", "group must be unknown, ah:<id> or group:<uuid>")
    if (from_ is None) != (to is None):
        raise ApiError(422, "invalid_request", "give both from and to, or neither")
    days = None
    if from_ is not None and to is not None:
        found = day_range(from_, to)
        days = (found.start, found.end)
    user_ids = await resolve_scope(scope, user_id, session)
    store_id = await _store_filter(request, session, user_id, in_store)
    return await list_products(
        session,
        user_ids,
        user_id,
        ProductFilters(
            query=q, taxonomy_id=taxonomy_id, group_key=group, days=days, store_id=store_id
        ),
        sort,
        limit,
        offset,
    )


@router.get("/catalogue/products")
async def catalogue_products(
    request: Request,
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    q: Annotated[str, Query(max_length=MAX_QUERY)] = "",
    taxonomy_id: Annotated[int | None, Query(ge=1, le=schemas.BIGINT_MAX)] = None,
    sort: Annotated[CatalogueSort, Query()] = "name",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=schemas.BIGINT_MAX)] = 0,
    in_store: bool = False,
) -> schemas.CatalogueList:
    """Return the products of AH's range, one page at a time.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>"; it decides what times_bought counts.
    :param q: Words that must each appear in the title or brand, ignoring case and accents.
    :param taxonomy_id: An AH category; products in it or below it are listed.
    :param sort: "name" or "price" (per kg or litre).
    :param limit: The most products to return.
    :param offset: How many products to skip.
    :param in_store: Only products the viewer's store carries, as AH last said; none when the
        viewer chose no store.
    :return: The page and the number of products that match.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    user_ids = await resolve_scope(scope, user_id, session)
    store_id = await _store_filter(request, session, user_id, in_store)
    return await list_catalogue(
        session, user_ids, q, taxonomy_id, sort, limit, offset, store_id=store_id
    )
