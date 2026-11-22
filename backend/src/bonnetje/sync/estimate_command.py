"""The estimate-categories command: search AH for the categories of existing products.

A sync searches for at most MAX_SEARCHES products. This command runs the same search for a
user's whole backlog, with that user's AH account, in chunks of CHUNK_SEARCHES searches. Each
chunk holds the account lock and commits on its own. The command does not start while a sync
of the user is queued or running, and stops between chunks when one needs the account.
"""

import logging
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import text

from bonnetje.ah.client import AHError
from bonnetje.config import Settings
from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import AhAccount
from bonnetje.sync.estimates import EstimateStats, estimate_categories
from bonnetje.sync.jobs import IDLE, job_status
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.receipts import error_message
from bonnetje.sync.tokens import authorized_client

log = logging.getLogger("bonnetje.estimates")

CHUNK_SEARCHES = 40
COMMAND_MAX_SEARCHES = 2000


async def _estimate_chunk(
    user_id: UUID, settings: Settings, now: datetime, limit: int
) -> EstimateStats:
    """Search for at most limit products or texts, holding the account lock and committing.

    :raises AccountBusy: If a sync of the user is queued or running, or holds the lock.
    """
    async with account_lock(user_id):
        state, _, _ = await job_status(user_id)
        if state != IDLE:
            raise AccountBusy(f"a sync is {state} for this user")
        client = await authorized_client(user_id, settings, path="estimate-categories", now=now)
        try:
            async with user_session(user_id) as session:
                return await estimate_categories(session, client, user_id, now, max_searches=limit)
        finally:
            await client.aclose()


async def estimate_for_user(
    user_id: UUID, settings: Settings, *, now: datetime | None = None
) -> EstimateStats:
    """Search AH for the categories of all of a user's products that are due for a search.

    The work goes in chunks of CHUNK_SEARCHES searches. Each chunk takes the account lock,
    checks for a queued or running sync and commits in its own transaction, so a sync waits
    for at most one chunk and what was searched stays stored. It stops early when a sync of
    the user needs the account or AH fails; running it again continues with what is left.

    :param user_id: The user, whose AH account is used.
    :param settings: The app settings.
    :param now: The current time; defaults to the clock.
    :return: What was searched and found, with remaining counting what was not searched. When
        it stopped on an AH error after at least one chunk, error is set.
    :raises AccountBusy: If a sync of the user is queued or running, or holds the lock, before
        the first chunk.
    :raises AccountNotLinked: If the user has no AH account.
    :raises AHError: If AH cannot be reached or answers with an error in the first chunk.
    """
    now = now or datetime.now(UTC)
    total = EstimateStats()
    remaining = 0
    first = True
    while first or (remaining > 0 and total.products + total.texts < COMMAND_MAX_SEARCHES):
        limit = min(CHUNK_SEARCHES, COMMAND_MAX_SEARCHES - total.products - total.texts)
        try:
            chunk = await _estimate_chunk(user_id, settings, now, limit)
        except AccountBusy:
            if first:
                raise
            break
        except AHError as error:
            if first:
                raise
            log.warning("category search for user %s stopped: %s", user_id, error)
            total = replace(total, error=error_message(error))
            break
        first = False
        remaining = chunk.remaining
        total = EstimateStats(
            products=total.products + chunk.products,
            estimated=total.estimated + chunk.estimated,
            product_suggested=total.product_suggested + chunk.product_suggested,
            texts=total.texts + chunk.texts,
            suggested=total.suggested + chunk.suggested,
            requests=total.requests + chunk.requests,
        )
        if chunk.products + chunk.texts == 0:
            break
    return replace(total, remaining=remaining)


async def estimate_users(
    settings: Settings, user_id: UUID | None = None
) -> list[tuple[UUID, EstimateStats | str]]:
    """Run estimate_for_user for one user, or for every user whose AH account is usable.

    :param settings: The app settings.
    :param user_id: The user; None for every user with a linked account in status ok. A
        failure for one of them is logged and returned as its error text, and the others
        still run.
    :return: Each user with what was done, or the error text.
    :raises AccountBusy: If user_id is given and its account is busy.
    :raises AccountNotLinked: If user_id is given and has no AH account.
    :raises AHError: If user_id is given and AH fails.
    """
    if user_id is not None:
        return [(user_id, await estimate_for_user(user_id, settings))]
    async with system_session() as session:
        users = list((await session.execute(text("select bonnetje_all_user_ids()"))).scalars())
    results: list[tuple[UUID, EstimateStats | str]] = []
    for user in users:
        async with user_session(user) as session:
            account = await session.get(AhAccount, user)
            usable = account is not None and account.status == "ok"
        if not usable:
            continue
        try:
            results.append((user, await estimate_for_user(user, settings)))
        except Exception as error:
            log.exception("category search for user %s failed", user)
            results.append((user, error_message(error)))
    return results
