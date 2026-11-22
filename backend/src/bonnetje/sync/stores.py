"""Finding AH stores for a user who picks their own, during a web request.

A search asks AH once, with the instance's anonymous session (see bonnetje.sync.anonymous).
Renewing that session needs the crawl's lock, which a catalogue slice can hold for minutes, so
a search uses the stored access token as it is while it stays valid for VALID_MARGIN. Only
when it does not is the lock taken, waiting at most WAIT_SECONDS, to renew it. The client is
never renewed after the lock is let go, so AH rejecting its token ends the search.

Every store AH lists is kept in ah_store, which holds AH's data only.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.dialects.postgresql import insert

from bonnetje.ah.client import AHClient, AHGraphQLError
from bonnetje.ah.device import DeviceProfile, to_platform
from bonnetje.ah.stores import (
    Store,
    information_request,
    parse_search,
    parse_store,
    search_request,
    search_text,
)
from bonnetje.config import Settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import system_session
from bonnetje.db.models import AhAnonymousSession, AhStore
from bonnetje.sync.anonymous import anonymous_client
from bonnetje.sync.catalogue import CRAWL_LOCK
from bonnetje.sync.lock import named_lock

VALID_MARGIN = timedelta(minutes=5)
WAIT_SECONDS = 5.0


async def store_client(
    settings: Settings, *, http: httpx.AsyncClient | None = None, now: datetime | None = None
) -> AHClient:
    """Return a client with the anonymous session's access token, for one quick question.

    The caller closes the client.

    :param settings: The app settings.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :return: The client; it does not renew its token when AH rejects it.
    :raises LockBusy: If the token needs renewing and the crawl keeps the lock.
    :raises SessionFailed: If the session could not be created or renewed.
    """
    now = now or datetime.now(UTC)
    async with system_session() as session:
        row = await session.get(AhAnonymousSession, True)
        if (
            row is not None
            and row.access_expires_at is not None
            and row.access_expires_at - now > VALID_MARGIN
        ):
            device = DeviceProfile(
                row.device_model, row.device_os, to_platform(row.platform), row.installation_id
            )
            return AHClient(
                settings, access_token=decrypt(row.access_token_enc), http=http, device=device
            )
    async with named_lock(CRAWL_LOCK, wait_seconds=WAIT_SECONDS):
        client = await anonymous_client(settings, http=http, now=now)
    client.reauthorize = None
    return client


async def save_stores(stores: Iterable[Store], now: datetime) -> None:
    """Keep stores as AH listed them.

    :param stores: The stores.
    :param now: Stored as the time AH showed them.
    """
    rows = [
        {
            "id": store.id,
            "name": store.name,
            "store_type": store.store_type,
            "street": store.street,
            "house_number": store.house_number,
            "house_number_extra": store.house_number_extra,
            "postal_code": store.postal_code,
            "city": store.city,
            "fetched_at": now,
        }
        for store in {store.id: store for store in stores}.values()
    ]
    if not rows:
        return
    statement = insert(AhStore).values(rows)
    async with system_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[AhStore.id],
                set_={name: getattr(statement.excluded, name) for name in rows[0] if name != "id"},
            )
        )


async def search_stores(
    settings: Settings, text: str, *, http: httpx.AsyncClient | None = None
) -> list[Store]:
    """Find the stores near a postal code or place, nearest first, and keep them.

    :param settings: The app settings.
    :param text: What the user typed.
    :param http: Optional HTTP client for the AH requests.
    :return: The stores; none when AH refuses the search.
    :raises LockBusy: If the session needs renewing and the crawl keeps the lock.
    :raises AHError: If AH cannot be reached or rejects the session.
    """
    client = await store_client(settings, http=http)
    try:
        data = await client.graphql(*search_request(search_text(text)))
    except AHGraphQLError:
        return []
    finally:
        await client.aclose()
    stores = parse_search(data)
    await save_stores(stores, datetime.now(UTC))
    return stores


async def fetch_store(
    settings: Settings, store_id: int, *, http: httpx.AsyncClient | None = None
) -> Store | None:
    """Ask AH for one store's details and keep them.

    :param settings: The app settings.
    :param store_id: The store.
    :param http: Optional HTTP client for the AH requests.
    :return: The store, or None when AH knows no such store.
    :raises LockBusy: If the session needs renewing and the crawl keeps the lock.
    :raises AHError: If AH cannot be reached or rejects the session.
    """
    client = await store_client(settings, http=http)
    try:
        data = await client.graphql(*information_request(store_id))
    except AHGraphQLError:
        return None
    finally:
        await client.aclose()
    store = parse_store(data.get("storesInformation"))
    if store is None or store.id != store_id:
        return None
    await save_stores([store], datetime.now(UTC))
    return store
