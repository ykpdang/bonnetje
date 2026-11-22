"""The facts, today's price and the viewer's own offer shown on a product's page.

The facts are read from the stored AH response with its format's details function, so the
browser gets a typed shape and never AH's raw data. Prices come from the product's latest
fetch; the viewer's own offer from personal_price.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.formats import PRODUCT_FORMATS
from bonnetje.ah.formats.product_gql_2 import DELISTED_LABEL, STORE_ONLY_LABEL
from bonnetje.api import schemas
from bonnetje.db.models import CatalogueProduct, PersonalPrice, Product
from bonnetje.sync.products import REFETCH_PRODUCT

# Offers run for a week, so an own offer seen longer ago than this is likely over.
PERSONAL_OFFER_AGE = timedelta(days=7)
# Today's price is not shown when its fetch is older than the longest interval after which a
# product is fetched again.
TODAY_PRICE_AGE = REFETCH_PRODUCT
UNITS: dict[str, Literal["kg", "l"]] = {"KG": "kg", "LT": "l"}


def product_facts(ah_format: str | None, raw: Any) -> schemas.ProductFacts | None:
    """Read a product's facts from its stored response.

    :param ah_format: The format the response was stored in.
    :param raw: The stored product object.
    :return: The facts, or None when the format has no details function or nothing is
        stored.
    """
    module = PRODUCT_FORMATS.get(ah_format or "")
    details = getattr(module, "details", None)
    if details is None or not isinstance(raw, dict):
        return None
    found = details(raw)
    return schemas.ProductFacts(
        nutri_score=found.nutri_score,
        nutrition_basis=found.nutrition_basis,
        nutrients=[
            schemas.Nutrient(code=n.code, name=n.name, value=n.value) for n in found.nutrients
        ],
        ingredients=found.ingredients,
        allergens_contains=list(found.allergens_contains),
        allergens_may_contain=list(found.allergens_may_contain),
        flags=cast(list[schemas.ProductFlag], list(found.flags)),
        net_contents=[schemas.NetContent(amount=c.amount, unit=c.unit) for c in found.net_contents],
        storage=list(found.storage),
        origin=list(found.origin),
        gtin=found.gtin,
        availability=found.availability,
        availability_label=found.availability_label,
    )


def today_price(product: Product, now: datetime | None = None) -> schemas.TodayPrice | None:
    """Return a product's prices for everyone at its latest fetch.

    :param product: The product row.
    :param now: The current time; defaults to the clock.
    :return: The prices with the time of the fetch, or None when the latest fetch had none,
        is older than TODAY_PRICE_AGE, or shows that AH no longer sells the product.
    """
    if product.fetched_at < (now or datetime.now(UTC)) - TODAY_PRICE_AGE:
        return None
    facts = product_facts(product.ah_format, product.raw)
    if facts is not None and facts.availability == "delisted":
        return None
    if all(
        value is None for value in (product.was_cents, product.now_cents, product.unit_price_cents)
    ):
        return None
    unit = UNITS.get(product.unit_price_unit or "")
    offer = product.offer.get("description") if isinstance(product.offer, dict) else None
    return schemas.TodayPrice(
        fetched_at=product.fetched_at,
        was_cents=product.was_cents,
        now_cents=product.now_cents,
        unit_price_cents=product.unit_price_cents if unit else None,
        unit_price_unit=unit,
        offer=offer if isinstance(offer, str) else None,
    )


def catalogue_facts(item: CatalogueProduct) -> schemas.ProductFacts | None:
    """Read what the catalogue crawl knows about a product.

    :param item: The catalogue row.
    :return: The Nutri-Score and availability, or None when the row has neither.
    """
    availability: Literal["delisted", "store_only", "other"] | None = None
    label = (item.availability_label or "").strip() or None
    if item.gone_at is not None or (label and label.lower() == DELISTED_LABEL):
        availability, label = "delisted", None
    elif label and label.lower() == STORE_ONLY_LABEL:
        availability, label = "store_only", None
    elif label:
        availability = "other"
    if item.nutri_score is None and availability is None:
        return None
    return schemas.ProductFacts(
        nutri_score=item.nutri_score,
        nutrition_basis=None,
        nutrients=[],
        ingredients=None,
        allergens_contains=[],
        allergens_may_contain=[],
        flags=[],
        net_contents=[],
        storage=[],
        origin=[],
        gtin=None,
        availability=availability,
        availability_label=label,
    )


def catalogue_price(item: CatalogueProduct) -> schemas.TodayPrice | None:
    """Return the regular price the catalogue crawl last saw, with the date it was seen.

    :param item: The catalogue row.
    :return: The shelf price and price per unit, or None when the row has no price.
    """
    if item.shelf_cents is None and item.unit_price_cents is None:
        return None
    unit = item.unit_price_unit if item.unit_price_unit in ("kg", "l") else None
    return schemas.TodayPrice(
        fetched_at=item.last_seen_at,
        was_cents=item.shelf_cents,
        now_cents=None,
        unit_price_cents=item.unit_price_cents if unit else None,
        unit_price_unit=cast(Literal["kg", "l"] | None, unit),
        offer=None,
    )


async def personal_offer(
    session: AsyncSession, viewer_id: UUID, webshop_id: int
) -> schemas.PersonalOffer | None:
    """Return the viewer's own offer on a product, if seen within PERSONAL_OFFER_AGE.

    :param session: A session for the viewer; personal_price has row-level security.
    :param viewer_id: The viewer.
    :param webshop_id: The product.
    :return: The newest own offer, or None when there is none or the newest row records that
        it ended.
    """
    row = (
        await session.execute(
            select(PersonalPrice)
            .where(
                PersonalPrice.user_id == viewer_id,
                PersonalPrice.webshop_id == webshop_id,
                PersonalPrice.observed_at >= func.now() - PERSONAL_OFFER_AGE,
            )
            .order_by(PersonalPrice.observed_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.offer, dict):
        return None
    description = row.offer.get("description") if isinstance(row.offer, dict) else None
    return schemas.PersonalOffer(
        observed_at=row.observed_at,
        now_cents=row.now_cents,
        description=description if isinstance(description, str) else None,
    )
