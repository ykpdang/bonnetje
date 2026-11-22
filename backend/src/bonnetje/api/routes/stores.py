"""The user's own AH store: GET, PUT and DELETE /api/store, and GET /api/store/search to find
one."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from bonnetje.ah.client import AHError
from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError
from bonnetje.config import Settings
from bonnetje.db.models import AhStore, UserStore
from bonnetje.stores import store_info, viewer_store
from bonnetje.sync.lock import LockBusy
from bonnetje.sync.stores import fetch_store, search_stores

router = APIRouter()

MIN_QUERY = 2
MAX_QUERY = 60


def _require_stores(settings: Settings) -> None:
    if not settings.stores_enabled:
        raise ApiError(409, "stores_off", "Choosing a store is switched off on this instance")


def _unavailable() -> ApiError:
    return ApiError(
        503, "ah_unavailable", "AH is not reachable right now, try again in a few minutes"
    )


@router.get("/store")
async def my_store(request: Request, user_id: CurrentUser, session: Db) -> schemas.MyStore:
    """Return the store the user chose.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The store, and whether choosing one is switched on.
    """
    store = await viewer_store(session, user_id)
    return schemas.MyStore(
        available=(await request_settings(request)).stores_enabled,
        store=store_info(store) if store is not None else None,
    )


@router.put("/store")
async def choose_store(
    request: Request, body: schemas.StoreChoice, user_id: CurrentUser, session: Db
) -> schemas.MyStore:
    """Make a store the user's own.

    A store a search listed is known already; any other is asked of AH once.

    :param request: The request, for the app settings.
    :param body: The store's id.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The store.
    :raises ApiError: 409 stores_off when choosing a store is switched off, 404 not_found for a
        store AH does not know, 503 ah_unavailable when AH cannot be asked.
    """
    settings = await request_settings(request)
    _require_stores(settings)
    if await session.get(AhStore, body.store_id) is None:
        try:
            found = await fetch_store(settings, body.store_id)
        except (AHError, LockBusy):
            raise _unavailable() from None
        if found is None:
            raise ApiError(404, "not_found", "AH knows no such store")
    statement = insert(UserStore).values(user_id=user_id, store_id=body.store_id)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserStore.user_id],
            set_={
                "store_id": statement.excluded.store_id,
                "chosen_at": statement.excluded.chosen_at,
            },
        )
    )
    store = await viewer_store(session, user_id)
    return schemas.MyStore(available=True, store=store_info(store) if store is not None else None)


@router.delete("/store", status_code=204)
async def clear_store(user_id: CurrentUser, session: Db) -> Response:
    """Forget the user's store.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty response.
    """
    await session.execute(delete(UserStore).where(UserStore.user_id == user_id))
    return Response(status_code=204)


@router.get("/store/search")
async def find_stores(
    request: Request,
    user_id: CurrentUser,
    q: Annotated[str, Query(min_length=MIN_QUERY, max_length=MAX_QUERY)],
) -> list[schemas.StoreInfo]:
    """Find the AH stores near a postal code or place, nearest first.

    :param request: The request, for the app settings.
    :param user_id: The logged-in user.
    :param q: A postal code (1234AB or 1234) or a place.
    :return: The stores; none when AH found none.
    :raises ApiError: 409 stores_off when choosing a store is switched off, 422 invalid_request
        for a search without letters or digits, 503 ah_unavailable when AH cannot be asked.
    """
    settings = await request_settings(request)
    _require_stores(settings)
    if not any(char.isalnum() for char in q):
        raise ApiError(422, "invalid_request", "Search for a postal code or a place")
    try:
        found = await search_stores(settings, q)
    except (AHError, LockBusy):
        raise _unavailable() from None
    return [
        schemas.StoreInfo(
            id=store.id,
            name=store.name,
            street=store.street,
            house_number=store.house_number,
            house_number_extra=store.house_number_extra,
            postal_code=store.postal_code,
            city=store.city,
        )
        for store in found
    ]
