"""The background worker: queues the daily syncs, runs queued jobs, sends notifications,
purges expired rows, runs the day's slice of the catalogue crawl, refreshes AH's similar
products that are due and checks which products the stores users chose carry."""

import asyncio
import logging
import signal
import time
from datetime import datetime
from datetime import time as day_time
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import update

from bonnetje.app_settings import SavedSettings, effective
from bonnetje.config import Settings
from bonnetje.db.engine import dispose_engine, process_engine, user_session
from bonnetje.db.models import AhAccount
from bonnetje.notify.service import Notifier
from bonnetje.startup import StartupError, check_startup, load_settings
from bonnetje.sync import jobs
from bonnetje.sync.assortment import run_assortment
from bonnetje.sync.catalogue import run_daily_slice
from bonnetje.sync.jobs import purge_expired
from bonnetje.sync.receipts import error_message, sync_account
from bonnetje.sync.similar import run_similar

log = logging.getLogger("bonnetje.worker")

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
POLL_SECONDS = 30
# bonnetje_claim_job requeues jobs running over an hour even while their lock is held; a sync
# must end well before that.
SYNC_TIMEOUT_SECONDS = 50 * 60
PROGRESS_INTERVAL_SECONDS = 2.0
TIMED_OUT = "Sync timed out"


def _now() -> datetime:
    return datetime.now(AMSTERDAM)


async def run_worker(settings: Settings, *, once: bool = False) -> None:
    """Queue the daily syncs and run queued jobs until stopped.

    Every 30 seconds, or once when `once` is set, this deletes expired sessions and invites,
    queues a sync for each account not yet synced today once the Amsterdam clock is past the
    sync hour, then claims and runs jobs until none are left, sends the notifications that
    are due, then runs the day's catalogue slice (see bonnetje.sync.catalogue), refreshes
    the similar products that are due (see bonnetje.sync.similar) and checks the chosen
    stores' range (see bonnetje.sync.assortment). SIGTERM and SIGINT stop it after the
    current job.

    :param settings: The settings built from the environment. Each step uses the settings in
        force: these with the values saved on the Admin page that apply (see
        bonnetje.app_settings).
    :param once: Do a single pass and return.
    """
    stop = asyncio.Event()
    if not once:
        _stop_on_signals(stop)
    notifier = Notifier(settings)
    saved = SavedSettings()
    while not stop.is_set():
        try:
            await _pass(settings, saved, stop, notifier)
        except Exception:
            log.exception("worker pass failed")
            if once:
                raise
        if once:
            return
        try:
            await asyncio.wait_for(stop.wait(), POLL_SECONDS)
        except TimeoutError:
            pass


def _stop_on_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


async def _pass(
    base: Settings, saved: SavedSettings, stop: asyncio.Event, notifier: Notifier
) -> None:
    """Run one worker pass.

    The settings in force are read again before each step, so a value saved on the Admin
    page applies from the next step on. Each step is separate: a failure in the daily
    queueing is logged and the queued jobs still run; a failure in the job loop is logged
    and the notifications and the catalogue slice still run. The steps after the jobs are
    skipped once a stop was requested.

    :param base: The settings built from the environment.
    :param saved: The values saved on the Admin page.
    :param stop: Set when the worker should stop.
    :param notifier: Sends the notifications.
    """
    await _purge()
    try:
        await _queue_and_run_jobs(await _in_force(base, saved), stop)
    except Exception:
        log.exception("could not queue or run sync jobs")
    if not stop.is_set():
        notifier.settings = await _in_force(base, saved)
        await _notify(notifier)
    if not stop.is_set():
        await _catalogue_slice(await _in_force(base, saved), _now())
    if not stop.is_set():
        await _similar(await _in_force(base, saved))
    if not stop.is_set():
        await _assortment(await _in_force(base, saved))


async def _in_force(base: Settings, saved: SavedSettings) -> Settings:
    """Return the settings in force.

    :param base: The settings built from the environment.
    :param saved: The values saved on the Admin page.
    :return: The base settings with the saved values that apply.
    """
    return effective(base, await saved.values())


async def _queue_and_run_jobs(settings: Settings, stop: asyncio.Event) -> None:
    now = _now().astimezone(AMSTERDAM)
    since = datetime.combine(now.date(), day_time(settings.sync_hour), tzinfo=AMSTERDAM)
    if now >= since:
        try:
            queued = await jobs.enqueue_daily(since)
        except Exception:
            log.exception("could not queue daily syncs")
        else:
            if queued:
                log.info("queued %d daily syncs", queued)
    while not stop.is_set():
        claimed = await jobs.claim_job()
        if claimed is None:
            break
        await _run_job(settings, *claimed)


async def _notify(notifier: Notifier) -> None:
    """Send the notifications that are due. A failure is logged and the pass goes on."""
    try:
        await notifier.run_pass(_now())
    except Exception:
        log.exception("notification pass failed")


async def _catalogue_slice(settings: Settings, now: datetime) -> None:
    """Run the day's catalogue slice. A failure is logged and the worker goes on."""
    try:
        result = await run_daily_slice(settings, now)
    except Exception:
        log.exception("catalogue slice failed")
        return
    if result is not None:
        log.info("catalogue slice: %s", result)


async def _similar(settings: Settings) -> None:
    """Refresh AH's similar products that are due. A failure is logged and the worker goes on."""
    try:
        done = await run_similar(settings)
    except Exception:
        log.exception("similar products refresh failed")
        return
    if done:
        log.info("read AH's similar products of %d products", done)


async def _assortment(settings: Settings) -> None:
    """Check the chosen stores' range. A failure is logged and the worker goes on."""
    try:
        done = await run_assortment(settings)
    except Exception:
        log.exception("store range check failed")
        return
    if done:
        log.info("checked %d products in the chosen stores", done)


async def _purge() -> None:
    """Delete expired sessions, invites, links and throttle rows.

    A failure is logged and the pass goes on.
    """
    try:
        purged = await purge_expired()
    except Exception:
        log.exception("could not purge expired rows")
        return
    if purged:
        log.info("purged %d expired sessions, invites, links and throttle rows", purged)


async def _run_job(settings: Settings, job_id: int, user_id: UUID) -> None:
    progress = _Progress(job_id, user_id)
    error: str | None = None
    try:
        await asyncio.wait_for(
            sync_account(user_id, settings, progress=progress), SYNC_TIMEOUT_SECONDS
        )
    except TimeoutError:
        log.warning("sync job %s for user %s timed out", job_id, user_id)
        error = TIMED_OUT
        await _record_account_error(user_id, TIMED_OUT)
    except Exception as exc:
        # The traceback goes to the operator log; tokens never appear in exception text.
        log.exception("sync job %s for user %s failed", job_id, user_id)
        error = error_message(exc)
    try:
        await jobs.finish_job(job_id, error)
    except Exception:
        # The job stays running; the orphan recovery requeues it.
        log.exception("could not finish sync job %s", job_id)


async def _record_account_error(user_id: UUID, message: str) -> None:
    try:
        async with user_session(user_id) as session:
            await session.execute(
                update(AhAccount)
                .where(AhAccount.user_id == user_id)
                .values(last_sync_error=message)
            )
    except Exception:
        log.exception("could not record the account error")


class _Progress:
    """Writes progress to the job at most every two seconds, and always the final call."""

    def __init__(self, job_id: int, user_id: UUID) -> None:
        self._job_id = job_id
        self._user_id = user_id
        self._last = float("-inf")

    async def __call__(self, done: int, total: int | None) -> None:
        now = time.monotonic()
        final = total is not None and done >= total
        if not final and now - self._last < PROGRESS_INTERVAL_SECONDS:
            return
        self._last = now
        try:
            await jobs.set_progress(self._job_id, self._user_id, done, total)
        except Exception:
            log.exception("could not record progress")


async def _main() -> None:
    settings = load_settings()
    try:
        async with process_engine().connect() as conn:
            await check_startup(settings, conn)
        await run_worker(settings)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(_main())
    except StartupError as exc:
        raise SystemExit(str(exc)) from None
