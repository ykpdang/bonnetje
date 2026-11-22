"""Tests for the job queue and the worker."""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import select

from bonnetje import worker
from bonnetje.ah.client import AHError, TokenSet
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import AhAccount, SyncJob
from bonnetje.sync import jobs
from bonnetje.sync.receipts import Progress, SyncResult
from bonnetje.sync.tokens import link_account

MakeUser = Callable[[str], Awaitable[UUID]]
AMS = worker.AMSTERDAM


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
async def clean(owner_url: str) -> None:
    await owner_exec(owner_url, "delete from sync_job")
    await owner_exec(owner_url, "delete from ah_account")


@pytest.fixture(autouse=True)
def catalogue_slices(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Keep the worker's catalogue slice away from AH and record when it is asked to run."""
    calls: list[datetime] = []

    async def fake(settings: Settings, now: datetime) -> None:
        calls.append(now)

    monkeypatch.setattr(worker, "run_daily_slice", fake)
    return calls


@pytest.fixture(autouse=True)
def similar_refreshes(monkeypatch: pytest.MonkeyPatch) -> list[Settings]:
    """Keep the worker's refresh of similar products away from AH and record its runs."""
    calls: list[Settings] = []

    async def fake(settings: Settings) -> int | None:
        calls.append(settings)
        return None

    monkeypatch.setattr(worker, "run_similar", fake)
    return calls


@pytest.fixture(autouse=True)
def assortment_checks(monkeypatch: pytest.MonkeyPatch) -> list[Settings]:
    """Keep the worker's store range check away from AH and record its runs."""
    calls: list[Settings] = []

    async def fake(settings: Settings) -> int | None:
        calls.append(settings)
        return None

    monkeypatch.setattr(worker, "run_assortment", fake)
    return calls


async def test_similar_products_are_refreshed_after_the_catalogue_slice(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    catalogue_slices: list[datetime],
    similar_refreshes: list[Settings],
    assortment_checks: list[Settings],
) -> None:
    clock_at(monkeypatch, 3)
    await worker.run_worker(settings, once=True)
    assert len(catalogue_slices) == 1
    assert similar_refreshes == [settings]
    assert assortment_checks == [settings]


@pytest.fixture
def settings() -> Settings:
    return get_settings()


async def owner_exec(owner_url: str, sql: str, *args: object) -> None:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(sql, *args)
    finally:
        await conn.close()


async def linked_user(make_user: MakeUser, settings: Settings) -> UUID:
    user = await make_user("worker")
    expires = datetime.now(UTC) + timedelta(days=7)
    await link_account(user, TokenSet("A1", "R1", expires, "member"), settings)
    return user


async def all_jobs(user: UUID) -> list[SyncJob]:
    async with user_session(user) as s:
        return list((await s.scalars(select(SyncJob).order_by(SyncJob.id))).all())


def clock_at(monkeypatch: pytest.MonkeyPatch, hour: int) -> None:
    fixed = datetime(2026, 11, 21, hour, 0, tzinfo=AMS)
    monkeypatch.setattr(worker, "_now", lambda: fixed)


async def ok(*args: object, **kwargs: object) -> SyncResult:
    return SyncResult(new_receipts=0)


async def test_enqueue_is_idempotent(make_user: MakeUser) -> None:
    user = await make_user("idem")
    await jobs.enqueue_sync(user)
    await jobs.enqueue_sync(user)
    assert [r.state for r in await all_jobs(user)] == ["queued"]
    assert await jobs.job_status(user) == ("queued", 0, None)


async def test_status_idle(make_user: MakeUser) -> None:
    user = await make_user("idle")
    assert await jobs.job_status(user) == ("idle", 0, None)


async def test_daily_enqueue_after_sync_hour(
    make_user: MakeUser, settings: Settings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings)
    await owner_exec(
        owner_url,
        "update ah_account set last_sync_at = $1 where user_id = $2",
        datetime(2026, 11, 20, 12, 0, tzinfo=AMS),
        user,
    )
    monkeypatch.setattr(worker, "sync_account", ok)
    settings = settings.model_copy(update={"sync_hour": 6})
    clock_at(monkeypatch, 5)
    await worker.run_worker(settings, once=True)
    assert await all_jobs(user) == []
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings, once=True)
    assert [r.state for r in await all_jobs(user)] == ["done"]


async def test_worker_uses_the_saved_sync_hour(
    make_user: MakeUser,
    settings: Settings,
    owner_url: str,
    monkeypatch: pytest.MonkeyPatch,
    clear_app_settings: None,
) -> None:
    user = await linked_user(make_user, settings)
    await owner_exec(owner_url, "update instance_setting set sync_hour = 23")
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings, once=True)
    assert await all_jobs(user) == []


async def test_env_sync_hour_beats_the_saved_one(
    make_user: MakeUser,
    settings: Settings,
    owner_url: str,
    monkeypatch: pytest.MonkeyPatch,
    clear_app_settings: None,
) -> None:
    user = await linked_user(make_user, settings)
    await owner_exec(owner_url, "update instance_setting set sync_hour = 23")
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings.model_copy(update={"sync_hour": 6}), once=True)
    assert [r.state for r in await all_jobs(user)] == ["done"]


async def test_worker_passes_saved_values_to_its_steps(
    settings: Settings,
    owner_url: str,
    monkeypatch: pytest.MonkeyPatch,
    similar_refreshes: list[Settings],
    clear_app_settings: None,
) -> None:
    await owner_exec(owner_url, "update instance_setting set similar_requests_per_day = 7")
    clock_at(monkeypatch, 3)
    await worker.run_worker(settings, once=True)
    assert similar_refreshes[-1].similar_requests_per_day == 7


async def test_failed_account_is_not_requeued_same_day(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[UUID] = []

    async def fake(user_id: UUID, *args: object, **kwargs: object) -> SyncResult:
        calls.append(user_id)
        raise AHError("AH is down")

    user = await linked_user(make_user, settings)
    monkeypatch.setattr(worker, "sync_account", fake)
    settings = settings.model_copy(update={"sync_hour": 6})
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings, once=True)
    await worker.run_worker(settings, once=True)
    assert calls == [user]
    assert [r.state for r in await all_jobs(user)] == ["failed"]


async def test_failure_from_yesterday_is_requeued(
    make_user: MakeUser, settings: Settings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings)
    yesterday = datetime(2026, 11, 20, 7, 0, tzinfo=AMS)
    await owner_exec(
        owner_url,
        "insert into sync_job (user_id, state, error, created_at, finished_at)"
        " values ($1, 'failed', 'x', $2, $2)",
        user,
        yesterday,
    )
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings.model_copy(update={"sync_hour": 6}), once=True)
    assert [r.state for r in await all_jobs(user)] == ["failed", "done"]


async def test_failed_daily_queueing_still_runs_queued_jobs(
    make_user: MakeUser,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken(since: datetime) -> int:
        raise RuntimeError("boom")

    user = await make_user("manual")
    await jobs.enqueue_sync(user)
    monkeypatch.setattr(jobs, "enqueue_daily", broken)
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 7)

    with caplog.at_level(logging.ERROR, logger="bonnetje.worker"):
        await worker.run_worker(settings.model_copy(update={"sync_hour": 6}), once=True)

    assert "could not queue daily syncs" in caplog.text
    assert [r.state for r in await all_jobs(user)] == ["done"]


async def test_timeout_sets_account_error(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(*args: object, **kwargs: object) -> SyncResult:
        await asyncio.sleep(10)
        return SyncResult(new_receipts=0)

    user = await linked_user(make_user, settings)
    await jobs.enqueue_sync(user)
    monkeypatch.setattr(worker, "sync_account", fake)
    monkeypatch.setattr(worker, "SYNC_TIMEOUT_SECONDS", 0.05)
    clock_at(monkeypatch, 3)
    await worker.run_worker(settings, once=True)
    async with user_session(user) as s:
        account = await s.get(AhAccount, user)
    assert account is not None
    assert account.last_sync_error == "Sync timed out"


async def test_worker_runs_job_once(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[UUID] = []

    async def fake(user_id: UUID, *args: object, **kwargs: object) -> SyncResult:
        calls.append(user_id)
        return SyncResult(new_receipts=1)

    monkeypatch.setattr(worker, "sync_account", fake)
    clock_at(monkeypatch, 3)
    user = await make_user("once")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    await worker.run_worker(settings, once=True)
    assert calls == [user]
    (row,) = await all_jobs(user)
    assert (row.state, row.error) == ("done", None)
    assert row.finished_at is not None


async def test_catalogue_slice_runs_after_the_jobs(
    make_user: MakeUser,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    catalogue_slices: list[datetime],
) -> None:
    order: list[str] = []

    async def fake_sync(*args: object, **kwargs: object) -> SyncResult:
        order.append("sync")
        return SyncResult(new_receipts=0)

    async def fake_slice(settings: Settings, now: datetime) -> None:
        order.append("catalogue")
        catalogue_slices.append(now)

    monkeypatch.setattr(worker, "sync_account", fake_sync)
    monkeypatch.setattr(worker, "run_daily_slice", fake_slice)
    clock_at(monkeypatch, 3)
    await jobs.enqueue_sync(await make_user("slice"))

    await worker.run_worker(settings, once=True)

    assert order == ["sync", "catalogue"]
    assert catalogue_slices == [datetime(2026, 11, 21, 3, tzinfo=AMS)]


async def test_failed_catalogue_slice_does_not_fail_the_pass(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(settings: Settings, now: datetime) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(worker, "run_daily_slice", broken)
    clock_at(monkeypatch, 3)

    with caplog.at_level(logging.ERROR, logger="bonnetje.worker"):
        await worker.run_worker(settings, once=True)

    assert "catalogue slice failed" in caplog.text


async def test_failed_job_records_error(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(*args: object, **kwargs: object) -> SyncResult:
        raise AHError("AH is down")

    monkeypatch.setattr(worker, "sync_account", fake)
    clock_at(monkeypatch, 3)
    user = await make_user("fail")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    (row,) = await all_jobs(user)
    assert (row.state, row.error) == ("failed", "AH is down")
    assert await jobs.job_status(user) == ("idle", 0, None)


async def test_unexpected_error_hides_text(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(*args: object, **kwargs: object) -> SyncResult:
        raise RuntimeError("Bearer secret-token")

    monkeypatch.setattr(worker, "sync_account", fake)
    clock_at(monkeypatch, 3)
    user = await make_user("secret")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    (row,) = await all_jobs(user)
    assert row.error == "Sync failed: RuntimeError"


async def test_failed_job_logs_traceback(
    make_user: MakeUser,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fake(*args: object, **kwargs: object) -> SyncResult:
        raise KeyError("detail")

    monkeypatch.setattr(worker, "sync_account", fake)
    clock_at(monkeypatch, 3)
    user = await make_user("logged")
    await jobs.enqueue_sync(user)
    with caplog.at_level(logging.ERROR, logger="bonnetje.worker"):
        await worker.run_worker(settings, once=True)
    (row,) = await all_jobs(user)
    [record] = [r for r in caplog.records if r.name == "bonnetje.worker"]
    assert isinstance(record.exc_info, tuple)
    assert isinstance(record.exc_info[1], KeyError)
    assert str(row.id) in record.getMessage()
    assert str(user) in record.getMessage()


async def test_timeout_fails_job(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(*args: object, **kwargs: object) -> SyncResult:
        await asyncio.sleep(10)
        return SyncResult(new_receipts=0)

    monkeypatch.setattr(worker, "sync_account", fake)
    monkeypatch.setattr(worker, "SYNC_TIMEOUT_SECONDS", 0.05)
    clock_at(monkeypatch, 3)
    user = await make_user("slow")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    (row,) = await all_jobs(user)
    assert (row.state, row.error) == ("failed", "Sync timed out")


async def test_progress_is_throttled_and_final_written(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(
        user_id: UUID, *args: object, progress: Progress, **kwargs: object
    ) -> SyncResult:
        for done in range(6):
            await progress(done, 5)
        return SyncResult(new_receipts=5)

    writes: list[tuple[int, int | None]] = []
    real = jobs.set_progress

    async def spy(job_id: int, user_id: UUID, done: int, total: int | None) -> None:
        writes.append((done, total))
        await real(job_id, user_id, done, total)

    monkeypatch.setattr(worker, "sync_account", fake)
    monkeypatch.setattr(jobs, "set_progress", spy)
    clock_at(monkeypatch, 3)
    user = await make_user("prog")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    assert writes == [(0, 5), (5, 5)]
    (row,) = await all_jobs(user)
    assert (row.done, row.total) == (5, 5)


async def owner_fetch(owner_url: str, sql: str, *args: object) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def test_worker_purges_expired_sessions_and_invites(
    make_user: MakeUser, settings: Settings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, guest = await make_user("purge"), await make_user("guest")
    prefix = secrets.token_hex(4)
    await owner_exec(
        owner_url,
        "insert into web_session (token_hash, user_id, expires_at) values"
        " ($1 || 'old', $2, now() - interval '1 minute'),"
        " ($1 || 'live', $2, now() + interval '1 day')",
        prefix,
        user,
    )
    [household] = await owner_fetch(
        owner_url, "insert into household (name, created_by) values ('h', $1) returning id", user
    )
    await owner_exec(
        owner_url,
        "insert into household_invite (token_hash, household_id, created_by, expires_at,"
        " used_by, used_at) values"
        " ($1 || 'old', $2, $3, now() - interval '1 minute', null, null),"
        " ($1 || 'used', $2, $3, now() - interval '1 minute', $4, now() - interval '1 day'),"
        " ($1 || 'live', $2, $3, now() + interval '1 day', null, null)",
        prefix,
        household["id"],
        user,
        guest,
    )
    clock_at(monkeypatch, 3)
    await worker.run_worker(settings, once=True)
    sessions = await owner_fetch(
        owner_url, "select token_hash from web_session where token_hash like $1 || '%'", prefix
    )
    invites = await owner_fetch(
        owner_url, "select token_hash from household_invite where token_hash like $1 || '%'", prefix
    )
    assert sorted(row["token_hash"] for row in sessions) == [f"{prefix}live"]
    assert sorted(row["token_hash"] for row in invites) == [f"{prefix}live", f"{prefix}used"]


async def test_purge_failure_does_not_stop_jobs(
    make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken() -> None:
        raise RuntimeError("purge failed")

    monkeypatch.setattr(worker, "purge_expired", broken)
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 3)
    user = await make_user("purge-broken")
    await jobs.enqueue_sync(user)
    await worker.run_worker(settings, once=True)
    assert [r.state for r in await all_jobs(user)] == ["done"]


async def test_failed_job_queueing_does_not_skip_notifications_and_the_slice(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    catalogue_slices: list[datetime],
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken() -> None:
        raise RuntimeError("claim failed")

    ran: list[str] = []

    async def fake_slice(settings: Settings, now: datetime) -> None:
        catalogue_slices.append(now)

    async def fake_notify(notifier: object) -> None:
        ran.append("notify")

    monkeypatch.setattr(worker.jobs, "claim_job", broken)
    monkeypatch.setattr(worker, "run_daily_slice", fake_slice)
    monkeypatch.setattr(worker, "_notify", fake_notify)
    clock_at(monkeypatch, 3)

    with caplog.at_level(logging.ERROR, logger="bonnetje.worker"):
        await worker.run_worker(settings, once=True)

    assert "could not queue or run sync jobs" in caplog.text
    assert ran == ["notify"]
    assert len(catalogue_slices) == 1


async def test_purge_function_only_for_the_app_role(owner_url: str) -> None:
    [row] = await owner_fetch(
        owner_url,
        "select prosecdef, proconfig,"
        " has_function_privilege('public', oid, 'execute') as public_may,"
        " has_function_privilege('bonnetje_app', oid, 'execute') as app_may"
        " from pg_proc where proname = 'bonnetje_purge_expired'",
    )
    assert (row["prosecdef"], row["proconfig"]) == (True, ["search_path=public, pg_temp"])
    assert (row["public_may"], row["app_may"]) == (False, True)


async def test_needs_relink_not_enqueued(
    make_user: MakeUser, settings: Settings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings)
    await owner_exec(
        owner_url, "update ah_account set status = 'needs_relink' where user_id = $1", user
    )
    monkeypatch.setattr(worker, "sync_account", ok)
    clock_at(monkeypatch, 7)
    await worker.run_worker(settings, once=True)
    assert await all_jobs(user) == []
