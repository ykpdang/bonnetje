"""AH's similar products, cached for the products whose alternatives depend on them.

A product's precise alternatives depend on AH's similar products only when its only
distinctive words are its brand's line names (see bonnetje.insights.matching). Showing the
alternatives marks such a product as wanted in ah_similar; that is a database write, never an
AH request. The worker then reads the lists of wanted products that were never read or were
read more than REFRESH ago, with the instance's anonymous session (see
bonnetje.sync.anonymous), PER_REQUEST products per request. A pass sends at most PASS_REQUESTS
requests in PASS_SECONDS, and a day at most similar_requests_per_day (counted since the worker
started). It holds the crawl's lock meanwhile, because two users of the anonymous session must
not renew it at the same time. Rows no page wanted for FORGET are deleted.

When AH answers a request of several products with a GraphQL error, the batch is split in
halves until the failing products are alone. A product that fails, or whose batch fails with
another AH error (which also stops the pass), keeps no list and is due again after a delay
that doubles with each failure, from RETRY up to REFRESH; it is not asked again before then,
so it does not hold up the products behind it.
"""

import logging
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHAuthError, AHClient, AHError, AHGraphQLError
from bonnetje.ah.similar import PER_REQUEST, parse_similar, similar_query
from bonnetje.config import Settings
from bonnetje.db.engine import system_session
from bonnetje.db.models import AhSimilar
from bonnetje.sync.anonymous import anonymous_client, forget_access_token
from bonnetje.sync.catalogue import CRAWL_LOCK
from bonnetje.sync.lock import LockBusy, named_lock

log = logging.getLogger("bonnetje.similar")

REFRESH = timedelta(days=7)
FORGET = timedelta(days=60)
# A wanted row's wanted_at is moved at most this often, so pages rarely write.
WANTED_STEP = timedelta(days=1)
# The most requests and seconds of one pass; the day's budget is a setting.
PASS_REQUESTS = 10
PASS_SECONDS = 60.0
# The delay after a product's first failure; it doubles with each failure, up to REFRESH.
RETRY = timedelta(hours=1)


async def mark_wanted(session: AsyncSession, webshop_ids: Iterable[int], now: datetime) -> None:
    """Record that the alternatives need AH's similar products of some products.

    :param session: Any session; ah_similar is shared.
    :param webshop_ids: The products.
    :param now: The current time.
    """
    ids = sorted(set(webshop_ids))
    if not ids:
        return
    statement = insert(AhSimilar).values([{"webshop_id": i, "wanted_at": now} for i in ids])
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[AhSimilar.webshop_id],
            set_={"wanted_at": statement.excluded.wanted_at},
            where=AhSimilar.wanted_at < now - WANTED_STEP,
        )
    )


async def load_similar(session: AsyncSession, webshop_ids: Iterable[int]) -> dict[int, list[int]]:
    """Load the cached similar products of some products.

    :param session: Any session.
    :param webshop_ids: The products.
    :return: The lists by webshop id, most similar first; products never read are left out.
    """
    ids = list(set(webshop_ids))
    if not ids:
        return {}
    rows = await session.execute(
        select(AhSimilar.webshop_id, AhSimilar.similar_ids).where(
            AhSimilar.webshop_id.in_(ids), AhSimilar.similar_ids.is_not(None)
        )
    )
    return {webshop_id: list(similar or []) for webshop_id, similar in rows}


async def _due(now: datetime, limit: int) -> list[int]:
    async with system_session() as session:
        await session.execute(delete(AhSimilar).where(AhSimilar.wanted_at < now - FORGET))
        rows = await session.scalars(
            select(AhSimilar.webshop_id)
            .where(or_(AhSimilar.fetched_at.is_(None), AhSimilar.fetched_at < now - REFRESH))
            .order_by(AhSimilar.fetched_at.asc().nulls_first(), AhSimilar.webshop_id)
            .limit(limit)
        )
        return list(rows)


async def _store(found: dict[int, list[int]], now: datetime) -> None:
    if not found:
        return
    rows = [
        {"webshop_id": webshop_id, "similar_ids": similar, "wanted_at": now, "fetched_at": now}
        for webshop_id, similar in found.items()
    ]
    statement = insert(AhSimilar).values(rows)
    async with system_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[AhSimilar.webshop_id],
                set_={
                    "similar_ids": statement.excluded.similar_ids,
                    "fetched_at": statement.excluded.fetched_at,
                },
            )
        )


@dataclass
class Budget:
    """The requests and time one pass may use.

    :param requests: The most requests.
    :param seconds: The most seconds before the pass stops asking.
    """

    requests: int
    seconds: float = PASS_SECONDS
    used: int = 0

    def __post_init__(self) -> None:
        self._deadline = time.monotonic() + self.seconds

    def spend(self) -> bool:
        """Count one request.

        :return: False, and nothing is counted, when the requests or the time are used up.
        """
        if self.used >= self.requests or time.monotonic() >= self._deadline:
            return False
        self.used += 1
        return True


# How often each product failed since the worker started, for the retry delay.
_failures: Counter[int] = Counter()
# The requests sent per day since the worker started, as (day, requests).
_spent: tuple[date, int] = (date.min, 0)


def _retry_at(webshop_id: int, now: datetime) -> datetime:
    """Return the fetched_at that makes a failed product due again after a growing delay."""
    delay = min(RETRY * 2 ** _failures[webshop_id], REFRESH)
    _failures[webshop_id] += 1
    return now - REFRESH + delay


async def _store_failed(webshop_ids: Iterable[int], now: datetime) -> None:
    """Leave the products without a list and due again later, behind the others."""
    rows = [
        {"webshop_id": i, "wanted_at": now, "fetched_at": _retry_at(i, now)} for i in webshop_ids
    ]
    if not rows:
        return
    statement = insert(AhSimilar).values(rows)
    async with system_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[AhSimilar.webshop_id],
                set_={"fetched_at": statement.excluded.fetched_at},
            )
        )


async def _ask(
    client: AHClient,
    batch: list[int],
    budget: Budget,
    found: dict[int, list[int]],
    failed: list[int],
) -> None:
    """Read one batch into found. A GraphQL error splits it in halves; a product that still
    fails alone goes to failed. What the budget cannot pay for is left out of both.

    :raises AHError: When AH fails in another way.
    """
    if not budget.spend():
        return
    try:
        found.update(parse_similar(await client.graphql(similar_query(batch)), batch))
    except AHGraphQLError:
        if len(batch) == 1:
            failed.append(batch[0])
            return
        middle = len(batch) // 2
        await _ask(client, batch[:middle], budget, found, failed)
        await _ask(client, batch[middle:], budget, found, failed)


async def refresh_due(client: AHClient, now: datetime, budget: Budget | None = None) -> int:
    """Read the similar products of the products that are due.

    Products AH refuses are due again after a delay that grows with each failure; products the
    budget did not reach stay due.

    :param client: A client with the anonymous session's token.
    :param now: The current time.
    :param budget: The requests and time to use; defaults to one pass's.
    :return: How many products got a list.
    :raises AHError: When AH fails other than with a GraphQL error; what was read before is
        stored, and the batch that failed is due again later.
    """
    budget = budget or Budget(PASS_REQUESTS)
    due = await _due(now, budget.requests * PER_REQUEST)
    done = 0
    for start in range(0, len(due), PER_REQUEST):
        batch = due[start : start + PER_REQUEST]
        found: dict[int, list[int]] = {}
        failed: list[int] = []
        try:
            await _ask(client, batch, budget, found, failed)
        except AHError as error:
            await _store(found, now)
            if not isinstance(error, AHAuthError):
                await _store_failed([i for i in batch if i not in found], now)
            raise
        await _store(found, now)
        await _store_failed(failed, now)
        for webshop_id in found:
            _failures.pop(webshop_id, None)
        done += len(found)
        if budget.used >= budget.requests:
            break
    return done


async def run_similar(
    settings: Settings, now: datetime | None = None, *, http: httpx.AsyncClient | None = None
) -> int | None:
    """Refresh the due similar products with the anonymous session, for the worker.

    Nothing runs when the catalogue is disabled, nothing is due, or the crawl holds the lock.

    :param settings: The app settings.
    :param now: The current time; defaults to the clock.
    :param http: Optional HTTP client for the AH requests.
    :return: How many products got a list, or None when nothing ran.
    """
    if not settings.catalogue_enabled:
        return None
    global _spent
    now = now or datetime.now(UTC)
    day, spent = _spent
    if day != now.date():
        day, spent = now.date(), 0
    left = settings.similar_requests_per_day - spent
    if left <= 0 or not await _due(now, 1):
        return None
    budget = Budget(min(PASS_REQUESTS, left))
    try:
        async with named_lock(CRAWL_LOCK):
            try:
                client = await anonymous_client(settings, http=http, now=now)
            except AHError as error:
                log.warning("could not read AH's similar products: %s", error)
                return None
            try:
                return await refresh_due(client, now, budget)
            except AHAuthError:
                await forget_access_token()
                log.warning("AH rejected the anonymous session while reading similar products")
                return None
            except AHError as error:
                log.warning("could not read AH's similar products: %s", error)
                return None
            finally:
                _spent = (day, spent + budget.used)
                await client.aclose()
    except LockBusy:
        return None
