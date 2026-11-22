"""The sync job queue: enqueueing, status, the SECURITY DEFINER queue functions, and the
purge of expired rows the worker runs with each pass."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import SyncJob

IDLE = "idle"


async def enqueue_sync(user_id: UUID) -> None:
    """Queue a sync for a user. Does nothing while one is queued or running.

    :param user_id: The user to sync.
    """
    async with user_session(user_id) as session:
        await session.execute(insert(SyncJob).values(user_id=user_id).on_conflict_do_nothing())


async def job_status(user_id: UUID) -> tuple[str, int, int | None]:
    """Return the state of a user's active job.

    :param user_id: The user to look up.
    :return: (state, receipts done, receipts total). The state is idle when no job is queued or
        running.
    """
    async with user_session(user_id) as session:
        row = (
            await session.execute(
                select(SyncJob.state, SyncJob.done, SyncJob.total).where(
                    SyncJob.state.in_(("queued", "running"))
                )
            )
        ).first()
    if row is None:
        return (IDLE, 0, None)
    return (row.state, row.done, row.total)


async def enqueue_daily(since: datetime) -> int:
    """Queue a sync for every linked account not synced since a moment.

    Accounts that need a relink and accounts with an active job are skipped.

    :param since: Accounts last synced before this are queued.
    :return: How many jobs were queued.
    """
    async with system_session() as session:
        result = await session.execute(
            text("select bonnetje_enqueue_daily(cast(:since as timestamptz))"), {"since": since}
        )
        return int(result.scalar_one())


async def claim_job() -> tuple[int, UUID] | None:
    """Claim the oldest queued job, first requeueing running jobs that lost their worker.

    A running job is requeued when its user's account lock is not held, which means its
    worker died, or when it has run over an hour.

    :return: (job id, user id), or None when no job is queued.
    """
    async with system_session() as session:
        row = (
            await session.execute(text("select job_id, user_id from bonnetje_claim_job()"))
        ).first()
    return None if row is None else (row.job_id, row.user_id)


async def finish_job(job_id: int, error: str | None) -> None:
    """Mark a job done, or failed when an error is given.

    :param job_id: The job to finish.
    :param error: A short message without secrets, or None on success.
    """
    async with system_session() as session:
        await session.execute(
            text("select bonnetje_finish_job(:id, :error)"), {"id": job_id, "error": error}
        )


async def purge_expired() -> int:
    """Delete expired login sessions, expired invites and password links nobody used, and
    login throttle rows without a recent failure.

    :return: How many rows were deleted.
    """
    async with system_session() as session:
        result = await session.execute(text("select bonnetje_purge_expired()"))
        return int(result.scalar_one())


async def set_progress(job_id: int, user_id: UUID, done: int, total: int | None) -> None:
    """Record how far a running job has come.

    :param job_id: The running job.
    :param user_id: The job's user.
    :param done: Receipts handled so far.
    :param total: Receipts to handle, once known.
    """
    async with user_session(user_id) as session:
        await session.execute(
            update(SyncJob).where(SyncJob.id == job_id).values(done=done, total=total)
        )
