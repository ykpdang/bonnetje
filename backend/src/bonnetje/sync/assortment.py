"""Which products the stores users chose carry, checked by the worker.

For every store at least one user chose as their own, the worker asks AH whether the store
carries each product, with the instance's anonymous session (see bonnetje.sync.anonymous) and
the store sent as the favourite store, PER_REQUEST products per request. The answers go to
store_assortment, which holds no user data. A product is due when it was never checked for
the store or was checked more than REFRESH ago.

The products are the catalogue's (only those still sold, with an hq id: products without one
are sold online only) and the products bought by the users who chose the store. Due products
are asked in this order: the products those users bought, then the other catalogue products
in their lowest categories (the alternatives come from there), then the rest of the
catalogue; within each, never checked first, then the oldest check. A store whose range does
not fit in a day's requests is so finished over the following days, most useful part first.

A pass sends at most PASS_REQUESTS requests in PASS_SECONDS, and a day at most
assortment_requests_per_day (counted since the worker started), like the similar products'
refresh (see bonnetje.sync.similar). It starts with the next store in turn and moves on to the
others while it has requests left. It holds the crawl's lock meanwhile, because two users of
the anonymous session must not renew it at the same time.

A product AH answers with an error keeps its earlier status and is due again after RETRY. A
product AH answers without a status gets none: nothing is claimed about it. Any other AH error
ends the pass; its batch stays due.
"""

import logging
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from bonnetje.ah.client import AHAuthError, AHClient, AHError
from bonnetje.ah.stores import PER_REQUEST, assortment_query, parse_assortment
from bonnetje.config import Settings
from bonnetje.db.engine import system_session
from bonnetje.db.models import StoreAssortment
from bonnetje.sync.anonymous import anonymous_client, forget_access_token
from bonnetje.sync.catalogue import CRAWL_LOCK
from bonnetje.sync.lock import LockBusy, named_lock
from bonnetje.sync.similar import Budget

log = logging.getLogger("bonnetje.assortment")

REFRESH = timedelta(days=7)
RETRY = timedelta(days=1)
# The most requests and seconds of one pass; the day's budget is a setting.
PASS_REQUESTS = 20
PASS_SECONDS = 60.0

_DUE = text(
    """
    with bought as (
        select webshop_id from bonnetje_store_bought(:store) as b (webshop_id)
    ),
    kinds as (
        select c.taxonomy_id from catalogue_product c join bought b using (webshop_id)
        where c.taxonomy_id is not null
        union
        select t.taxonomy_id from product_taxonomy t join bought b using (webshop_id)
    ),
    candidates as (
        select webshop_id, 0 as tier from bought
        union all
        select c.webshop_id,
            case when c.taxonomy_id in (select taxonomy_id from kinds) then 1 else 2 end
        from catalogue_product c
        where c.gone_at is null and c.hq_id is not null
    ),
    ranked as (
        select webshop_id, min(tier) as tier from candidates group by webshop_id
    )
    select r.webshop_id
    from ranked r
    left join store_assortment a on a.store_id = :store and a.webshop_id = r.webshop_id
    where a.checked_at is null or a.checked_at < :stale
    order by r.tier, a.checked_at nulls first, r.webshop_id
    limit :limit
    """
)

# The requests sent per day since the worker started, as (day, requests).
_spent: tuple[date, int] = (date.min, 0)
# How many passes ran, which decides the store a pass starts with.
_turn = 0


async def chosen_stores() -> list[int]:
    """Return the stores at least one user chose.

    :return: Their ids, lowest first.
    """
    async with system_session() as session:
        rows = await session.scalars(text("select * from bonnetje_chosen_stores()"))
        return list(rows)


async def due(store_id: int, now: datetime, limit: int) -> list[int]:
    """Return the products whose status in a store is due, most useful first.

    :param store_id: The store.
    :param now: The current time.
    :param limit: The most products to return.
    :return: Their webshop ids.
    """
    async with system_session() as session:
        rows = await session.scalars(
            _DUE, {"store": store_id, "stale": now - REFRESH, "limit": limit}
        )
        return list(rows)


async def _store(
    store_id: int, statuses: dict[int, str | None], failed: Iterable[int], now: datetime
) -> None:
    """Write what AH said, and make the failed products due again after RETRY."""
    async with system_session() as session:
        if statuses:
            answered = insert(StoreAssortment).values(
                [
                    {"store_id": store_id, "webshop_id": i, "status": s, "checked_at": now}
                    for i, s in statuses.items()
                ]
            )
            await session.execute(
                answered.on_conflict_do_update(
                    index_elements=[StoreAssortment.store_id, StoreAssortment.webshop_id],
                    set_={
                        "status": answered.excluded.status,
                        "checked_at": answered.excluded.checked_at,
                    },
                )
            )
        retry_at = now - REFRESH + RETRY
        rows = [
            {"store_id": store_id, "webshop_id": i, "status": None, "checked_at": retry_at}
            for i in failed
        ]
        if rows:
            refused = insert(StoreAssortment).values(rows)
            await session.execute(
                refused.on_conflict_do_update(
                    index_elements=[StoreAssortment.store_id, StoreAssortment.webshop_id],
                    set_={"checked_at": refused.excluded.checked_at},
                )
            )


async def refresh_store(client: AHClient, store_id: int, now: datetime, budget: Budget) -> int:
    """Check the due products of one store, as far as the budget reaches.

    :param client: A client with the anonymous session's token.
    :param store_id: The store.
    :param now: The current time, stored as the check time.
    :param budget: The requests and time left; spent here.
    :return: How many products got an answer.
    :raises AHError: When AH fails other than with GraphQL errors; what was read before is
        stored and the failed batch stays due.
    """
    left = budget.requests - budget.used
    if left <= 0:
        return 0
    products = await due(store_id, now, left * PER_REQUEST)
    done = 0
    for start in range(0, len(products), PER_REQUEST):
        if not budget.spend():
            break
        batch = products[start : start + PER_REQUEST]
        data, errors = await client.graphql_with_errors(assortment_query(batch), store_id=store_id)
        statuses, failed = parse_assortment(data, errors, batch)
        await _store(store_id, statuses, failed, now)
        done += len(statuses)
    return done


async def run_assortment(
    settings: Settings, now: datetime | None = None, *, http: httpx.AsyncClient | None = None
) -> int | None:
    """Check the due products of the chosen stores with the anonymous session, for the worker.

    Nothing runs when "my store" is off (see Settings.stores_enabled), the day's requests are
    used, nothing is due, or the crawl holds the lock.

    :param settings: The app settings.
    :param now: The current time; defaults to the clock.
    :param http: Optional HTTP client for the AH requests.
    :return: How many products got an answer, or None when nothing ran.
    """
    if not settings.stores_enabled:
        return None
    global _spent, _turn
    now = now or datetime.now(UTC)
    day, spent = _spent
    if day != now.date():
        day, spent = now.date(), 0
    left = settings.assortment_requests_per_day - spent
    stores = await chosen_stores()
    if left <= 0 or not stores:
        return None
    start = _turn % len(stores)
    order = [store for store in stores[start:] + stores[:start] if await due(store, now, 1)]
    if not order:
        return None
    _turn += 1
    budget = Budget(min(PASS_REQUESTS, left), PASS_SECONDS)
    try:
        async with named_lock(CRAWL_LOCK):
            try:
                client = await anonymous_client(settings, http=http, now=now)
            except AHError as error:
                log.warning("could not check the stores' range: %s", error)
                return None
            done = 0
            try:
                for store_id in order:
                    done += await refresh_store(client, store_id, now, budget)
                    if budget.used >= budget.requests:
                        break
            except AHAuthError:
                await forget_access_token()
                log.warning("AH rejected the anonymous session while checking the stores' range")
            except AHError as error:
                log.warning("could not check the stores' range: %s", error)
            finally:
                _spent = (day, spent + budget.used)
                await client.aclose()
            return done
    except LockBusy:
        return None
