"""The viewer's own store, and what it carries, for the pages.

A user may choose one AH store as theirs. Pages show the viewer's store, also in a household
scope, and only what AH said about it (see bonnetje.sync.assortment): a product that was never
checked, or that AH answered without a status, is neither in nor out of the store.
"""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.stores import IN_STORE
from bonnetje.api import schemas
from bonnetje.config import Settings
from bonnetje.db.models import AhStore, StoreAssortment, UserStore


async def viewer_store(
    session: AsyncSession, user_id: UUID, settings: Settings | None = None
) -> AhStore | None:
    """Load the store a user chose.

    :param session: A session for the user; user_store has row-level security.
    :param user_id: The user.
    :param settings: When given, no store is returned while "my store" is switched off, so
        pages show nothing about stores.
    :return: The store, or None when they chose none.
    """
    if settings is not None and not settings.stores_enabled:
        return None
    return (
        await session.scalars(
            select(AhStore)
            .join(UserStore, UserStore.store_id == AhStore.id)
            .where(UserStore.user_id == user_id)
        )
    ).one_or_none()


def store_info(store: AhStore) -> schemas.StoreInfo:
    """Return a store as the API shows it.

    :param store: The stored store.
    :return: Its id, name and address.
    """
    return schemas.StoreInfo(
        id=store.id,
        name=store.name,
        street=store.street,
        house_number=store.house_number,
        house_number_extra=store.house_number_extra,
        postal_code=store.postal_code,
        city=store.city,
    )


async def store_statuses(
    session: AsyncSession, store_id: int, webshop_ids: Iterable[int]
) -> dict[int, StoreAssortment]:
    """Load what AH said about some products in a store.

    :param session: Any session; store_assortment is shared.
    :param store_id: The store.
    :param webshop_ids: The products.
    :return: The rows with a status by webshop id; products without one are left out.
    """
    ids = list(set(webshop_ids))
    if not ids:
        return {}
    rows = await session.scalars(
        select(StoreAssortment).where(
            StoreAssortment.store_id == store_id,
            StoreAssortment.webshop_id.in_(ids),
            StoreAssortment.status.is_not(None),
        )
    )
    return {row.webshop_id: row for row in rows}


def carried(store_id: int) -> Select[int]:
    """Select the products a store carries, as AH last said.

    :param store_id: The store.
    :return: A query of their webshop ids.
    """
    return select(StoreAssortment.webshop_id).where(
        StoreAssortment.store_id == store_id, StoreAssortment.status == IN_STORE
    )
