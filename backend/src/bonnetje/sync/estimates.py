"""Searching AH for a category for the products of a user that have none.

AH gives no category for products it no longer sells, and cannot resolve some receipt
products (store items) to a webshop product at all. For each such product the user bought,
estimate_categories searches AH's product search and applies the rules in
bonnetje.categories.estimate:

- a product without a category is searched by brand and title; a match becomes its estimated
  category in product_estimate, which counts in every category view; without one, a looser
  match from the same search becomes a suggestion there, which never counts by itself;
- a receipt product without a webshop product is searched by its receipt text; a match
  becomes a suggestion in hq_suggestion, which the user may choose but which never counts by
  itself.

Every search is recorded, also one without a match, with its time. A product or receipt
product is not searched again within RESEARCH_AFTER, and one that got a match is not searched
again at all. SEARCH_BATCH searches go in one request and a run makes at most max_searches
searches; the rest wait for the next run.

When AH answers a batch with a GraphQL error, its searches are sent again one at a time. A
search that AH still rejects is recorded as searched without a match, so it waits for
RESEARCH_AFTER like any other search without a match and does not block the ones after it.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient, AHGraphQLError
from bonnetje.ah.search import parse_hits, search_request
from bonnetje.categories.estimate import (
    Match,
    product_match,
    product_suggestion,
    search_text,
    text_suggestion,
)
from bonnetje.db.models import (
    HqProduct,
    HqSuggestion,
    LineOverride,
    Product,
    ProductEstimate,
    ProductTaxonomy,
    Receipt,
    ReceiptLine,
)
from bonnetje.sync.products import insert_taxonomy_nodes

log = logging.getLogger("bonnetje.estimates")

MAX_SEARCHES = 40
SEARCH_BATCH = 5
RESEARCH_AFTER = timedelta(days=30)


@dataclass(frozen=True)
class EstimateStats:
    """What estimate_categories did.

    products and texts are how many products and receipt texts were searched; estimated is
    how many products got an estimate and product_suggested how many got a suggestion
    instead; suggested is how many receipt texts got a suggestion. remaining is how many
    still wait for a search because of the limit per run. requests is the number of requests
    sent to AH. error is set when a run of several chunks stopped on an AH error, without
    tokens in its text.
    """

    products: int = 0
    estimated: int = 0
    product_suggested: int = 0
    texts: int = 0
    suggested: int = 0
    remaining: int = 0
    requests: int = 0
    error: str | None = None


@dataclass(frozen=True)
class _Search:
    text: str
    webshop_id: int | None = None
    title: str = ""
    brand: str | None = None
    hq_id: int | None = None


async def _products_to_search(session: AsyncSession, user_id: UUID, now: datetime) -> list[_Search]:
    """Return the user's products without a category that are due for a search."""
    rows = await session.execute(
        select(Product.webshop_id, Product.title, Product.brand)
        .join(HqProduct, HqProduct.webshop_id == Product.webshop_id)
        .join(ReceiptLine, ReceiptLine.hq_id == HqProduct.hq_id)
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
        .outerjoin(ProductEstimate, ProductEstimate.webshop_id == Product.webshop_id)
        .where(
            ReceiptLine.user_id == user_id,
            ProductTaxonomy.webshop_id.is_(None),
            or_(
                ProductEstimate.webshop_id.is_(None),
                and_(
                    ProductEstimate.taxonomy_id.is_(None),
                    ProductEstimate.searched_at < now - RESEARCH_AFTER,
                ),
            ),
        )
        .distinct()
        .order_by(Product.webshop_id)
    )
    return [
        _Search(search_text(title, brand), webshop_id=webshop_id, title=title, brand=brand)
        for webshop_id, title, brand in rows
    ]


async def _texts_to_search(session: AsyncSession, user_id: UUID, now: datetime) -> list[_Search]:
    """Return the user's receipt products without a webshop product that are due for a search.

    Each is searched by its newest receipt text. Products the user already put in a group or
    category are left out.
    """
    resolved = exists().where(
        HqProduct.hq_id == ReceiptLine.hq_id, HqProduct.webshop_id.is_not(None)
    )
    overridden = exists().where(
        LineOverride.user_id == user_id, LineOverride.hq_id == ReceiptLine.hq_id
    )
    rows = await session.execute(
        select(ReceiptLine.hq_id, ReceiptLine.name)
        .join(
            Receipt,
            and_(Receipt.id == ReceiptLine.receipt_id, Receipt.user_id == ReceiptLine.user_id),
        )
        .outerjoin(HqSuggestion, HqSuggestion.hq_id == ReceiptLine.hq_id)
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.hq_id.is_not(None),
            ~resolved,
            ~overridden,
            or_(
                HqSuggestion.hq_id.is_(None),
                and_(
                    HqSuggestion.taxonomy_id.is_(None),
                    HqSuggestion.searched_at < now - RESEARCH_AFTER,
                ),
            ),
        )
        .ext(distinct_on(ReceiptLine.hq_id))
        .order_by(ReceiptLine.hq_id, Receipt.purchased_at.desc(), ReceiptLine.id.desc())
    )
    return [_Search(name, hq_id=hq_id) for hq_id, name in rows if hq_id is not None and name]


def _found(match: Match | None, now: datetime) -> dict[str, Any]:
    return {
        "searched_at": now,
        "taxonomy_id": match.hit.path[-1][0] if match else None,
        "source_webshop_id": match.hit.webshop_id if match else None,
        "source_title": match.hit.title if match else None,
        "score": match.score if match else None,
    }


def _suggested(match: Match | None) -> dict[str, Any]:
    return {
        "suggested_taxonomy_id": match.hit.path[-1][0] if match else None,
        "suggested_webshop_id": match.hit.webshop_id if match else None,
        "suggested_title": match.hit.title if match else None,
        "suggested_score": match.score if match else None,
    }


async def _store(
    session: AsyncSession,
    estimates: list[dict[str, Any]],
    suggestions: list[dict[str, Any]],
    paths: list[list[tuple[int, str]]],
) -> None:
    """Store searched products and receipt products, replacing earlier searches."""
    await insert_taxonomy_nodes(session, paths)
    for model, key, rows in (
        (ProductEstimate, ProductEstimate.webshop_id, estimates),
        (HqSuggestion, HqSuggestion.hq_id, suggestions),
    ):
        if not rows:
            continue
        statement = insert(model).values(rows)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[key],
                set_={
                    name: getattr(statement.excluded, name)
                    for name in rows[0]
                    if name not in ("webshop_id", "hq_id")
                },
            )
        )


async def _run_batch(
    session: AsyncSession, client: AHClient, batch: Sequence[_Search], now: datetime
) -> tuple[int, int, int]:
    """Search AH for one batch and store the results.

    :return: How many products got an estimate, how many got a suggestion instead, and how
        many receipt texts got a suggestion.
    """
    query, variables = search_request([search.text for search in batch])
    data = await client.graphql(query, variables)
    return await _store_results(session, batch, data, now)


async def _store_results(
    session: AsyncSession, batch: Sequence[_Search], data: dict[str, Any] | None, now: datetime
) -> tuple[int, int, int]:
    """Match the answer of a batch to its searches and store the results.

    :param data: AH's answer, or None to record every search as searched without a match.
    :return: As _run_batch.
    """
    estimates: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []
    paths: list[list[tuple[int, str]]] = []
    for index, search in enumerate(batch):
        hits = parse_hits(data.get(f"s{index}") if data is not None else None)
        if search.webshop_id is not None:
            match = product_match(search.webshop_id, search.title, search.brand, hits)
            loose = None
            if match is None:
                loose = product_suggestion(search.webshop_id, search.title, search.brand, hits)
                if loose is not None:
                    paths.append(loose.hit.path)
            estimates.append(
                {"webshop_id": search.webshop_id, **_found(match, now), **_suggested(loose)}
            )
        else:
            match = text_suggestion(search.text, hits)
            suggestions.append({"hq_id": search.hq_id, "query": search.text, **_found(match, now)})
        if match is not None:
            paths.append(match.hit.path)
    await _store(session, estimates, suggestions, paths)
    return (
        sum(1 for row in estimates if row["taxonomy_id"] is not None),
        sum(1 for row in estimates if row["suggested_taxonomy_id"] is not None),
        sum(1 for row in suggestions if row["taxonomy_id"] is not None),
    )


async def _run_isolated(
    session: AsyncSession, client: AHClient, batch: Sequence[_Search], now: datetime
) -> tuple[int, int, int, int]:
    """Run a batch; when AH rejects it, run its searches one at a time.

    :return: As _run_batch, then the number of requests sent.
    :raises AHError: If a request fails other than with a GraphQL error.
    """
    try:
        return (*await _run_batch(session, client, batch, now), 1)
    except AHGraphQLError as error:
        if len(batch) == 1:
            log.warning("AH rejected the search %r: %s", batch[0].text, error)
            return (*await _store_results(session, batch, None, now), 1)
    totals = [0, 0, 0, 1]
    for search in batch:
        for position, value in enumerate(await _run_isolated(session, client, [search], now)):
            totals[position] += value
    return (totals[0], totals[1], totals[2], totals[3])


async def estimate_categories(
    session: AsyncSession,
    client: AHClient,
    user_id: UUID,
    now: datetime,
    *,
    max_searches: int = MAX_SEARCHES,
) -> EstimateStats:
    """Search AH for a category for the user's products that have none, and store the results.

    Products come before receipt texts. Each batch is stored before the next is searched, so
    the results of earlier batches stay in the session when a later request fails. A search that
    AH rejects with a GraphQL error is recorded without a match and does not stop the others.

    :param session: A session of the user; the estimate tables are shared.
    :param client: A client with the user's AH token.
    :param user_id: The user whose products to search for.
    :param now: The current time, stored as the search time.
    :param max_searches: The most searches to make.
    :return: What was searched and found.
    :raises AHError: If a request to AH fails.
    """
    products = await _products_to_search(session, user_id, now)
    texts = await _texts_to_search(session, user_id, now)
    todo = (products + texts)[:max_searches]
    estimated = product_suggested = suggested = requests = 0
    for start in range(0, len(todo), SEARCH_BATCH):
        found, loose, found_texts, sent = await _run_isolated(
            session, client, todo[start : start + SEARCH_BATCH], now
        )
        requests += sent
        estimated += found
        product_suggested += loose
        suggested += found_texts
    searched_products = min(len(products), len(todo))
    stats = EstimateStats(
        products=searched_products,
        estimated=estimated,
        product_suggested=product_suggested,
        texts=len(todo) - searched_products,
        suggested=suggested,
        remaining=len(products) + len(texts) - len(todo),
        requests=requests,
    )
    log.info("category search for user %s: %s", user_id, stats)
    return stats
