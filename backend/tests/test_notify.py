"""The worker's notification pass, with a fake Apprise."""

import json
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import pytest
from fake_apprise import FakeApprise
from sqlalchemy import select
from test_api_data import _receipt

from bonnetje import worker
from bonnetje.config import Settings, get_settings
from bonnetje.crypto import encrypt
from bonnetje.db.engine import user_session
from bonnetje.db.models import NotificationSetting, NotificationTarget
from bonnetje.notify import service
from bonnetje.notify.service import (
    NOTIFY_LOCK,
    RETRY_AFTER,
    Notifier,
    last_monthly_slot,
    last_weekly_slot,
    summary_due,
)
from bonnetje.periods import AMSTERDAM
from bonnetje.sync.lock import named_lock

MakeUser = Callable[[str], Awaitable[UUID]]
URL = "ntfy://secret-topic-1"
MONDAY_MORNING = datetime(2026, 11, 23, 9, 0, tzinfo=AMSTERDAM)


@pytest.fixture(autouse=True)
async def _clean(owner_url: str, app_db: None) -> AsyncIterator[None]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    await conn.execute("delete from notification_target")
    await conn.execute("delete from notification_setting")
    yield
    await conn.close()


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


@pytest.fixture
def notifier() -> Notifier:
    return Notifier(get_settings())


async def subscriber(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    *urls: str,
    sent_ago: timedelta = timedelta(days=30),
    **settings: object,
) -> UUID:
    """A user with targets whose summaries are long overdue, and the given settings."""
    user = await make_user("notified")
    await owner.execute(
        "insert into notification_setting (user_id, weekly_sent_at, monthly_sent_at)"
        " values ($1, $2, $2)",
        user,
        MONDAY_MORNING - sent_ago,
    )
    for name, value in settings.items():
        await owner.execute(
            f"update notification_setting set {name} = $2 where user_id = $1", user, value
        )
    for url in urls or (URL,):
        await owner.execute(
            "insert into notification_target (user_id, url_enc, kind) values ($1, $2, 'ntfy')",
            user,
            encrypt(url),
        )
    return user


async def link(owner: asyncpg.Connection, user: UUID, status: str = "ok") -> None:
    await owner.execute(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, status)"
        " values ($1, 'a', 'r', $2) on conflict (user_id) do update set status = $2",
        user,
        status,
    )


async def quiet(owner: asyncpg.Connection, user: UUID) -> None:
    """Keep the summaries out of a test about something else."""
    await owner.execute(
        "update notification_setting set weekly_enabled = false, monthly_enabled = false"
        " where user_id = $1",
        user,
    )


async def test_the_needs_relink_message_is_sent_once_per_occurrence(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await link(owner, user, "needs_relink")

    await notifier.run_pass(MONDAY_MORNING)
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=1))
    [(url, title, body)] = fake_apprise.sent
    assert url == URL
    assert "link" in title.lower() and "http://localhost:8000/" in body

    await link(owner, user, "ok")
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=2))
    assert len(fake_apprise.sent) == 1

    await link(owner, user, "needs_relink")
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=3))
    assert len(fake_apprise.sent) == 2


async def test_a_disabled_user_gets_nothing(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await link(owner, user, "needs_relink")
    await owner.execute("update notification_target set test_requested_at = now()")
    await owner.execute("update app_user set disabled_at = now() where id = $1", user)
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.attempts == []

    await owner.execute("update app_user set disabled_at = null where id = $1", user)
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.attempts != []


async def test_events_can_be_switched_off_per_user(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(
        make_user, owner, notify_relink=False, weekly_enabled=False, monthly_enabled=False
    )
    await link(owner, user, "needs_relink")
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []


async def _job(owner: asyncpg.Connection, user: UUID, state: str, finished: datetime) -> None:
    await owner.execute(
        "insert into sync_job (user_id, state, finished_at, error) values ($1, $2, $3, $4)",
        user,
        state,
        finished,
        "AH said no" if state == "failed" else None,
    )


async def test_repeated_sync_failures_are_sent_once_until_a_sync_works(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await link(owner, user)
    await owner.execute(
        "update ah_account set last_sync_error = 'AH is down' where user_id = $1", user
    )
    for days_ago in (3, 2):
        await _job(owner, user, "failed", MONDAY_MORNING - timedelta(days=days_ago))
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []

    await _job(owner, user, "failed", MONDAY_MORNING - timedelta(days=1))
    await notifier.run_pass(MONDAY_MORNING)
    await notifier.run_pass(MONDAY_MORNING + timedelta(hours=1))
    [(_, title, body)] = fake_apprise.sent
    assert "failing" in title and "3 days" in body and "AH is down" in body

    await _job(owner, user, "done", MONDAY_MORNING + timedelta(hours=2))
    await notifier.run_pass(MONDAY_MORNING + timedelta(hours=3))
    for days in (1, 2, 3):
        await _job(owner, user, "failed", MONDAY_MORNING + timedelta(days=days))
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=3, hours=1))
    assert len(fake_apprise.sent) == 2


async def test_failures_on_one_day_do_not_count_as_days(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await link(owner, user)
    for hours in range(4):
        await _job(owner, user, "failed", MONDAY_MORNING - timedelta(hours=hours))
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []


async def _weeks(owner: asyncpg.Connection, user: UUID, last_week_cents: int = 15000) -> None:
    """Eight earlier weeks of 50 euro, then 150 euro in the week of 16 to 22 November."""
    for weeks_back in range(1, 9):
        at = datetime(2026, 11, 16, 12, tzinfo=UTC) - timedelta(weeks=weeks_back)
        await _receipt(owner, user, at, total=5000)
    await _receipt(owner, user, datetime(2026, 11, 16, 12, tzinfo=UTC), total=last_week_cents)


async def test_the_weekly_summary_has_the_total_budget_findings_and_a_link(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, monthly_enabled=False)
    await _weeks(owner, user)
    await owner.execute(
        "insert into budget (user_id, category_key, amount_cents) values ($1, null, 40000)", user
    )

    await notifier.run_pass(MONDAY_MORNING)
    [(_, title, body)] = fake_apprise.sent
    assert title == "Bonnetje: your week of 16 Nov to 22 Nov"
    assert "You spent €150,00 last week, usually €50,00 (+200%)." in body
    assert "Budget for November so far: spent €250,00 of €400,00" in body
    assert "Worth a look:" in body and "- Spending was €150,00, usually €50,00" in body
    assert body.endswith("Open Bonnetje: http://localhost:8000/")

    await notifier.run_pass(MONDAY_MORNING + timedelta(hours=1))
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=3))
    assert len(fake_apprise.sent) == 1
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=7))
    assert len(fake_apprise.sent) == 2


async def _discount(owner: asyncpg.Connection, receipt: int, user: UUID, *rows: tuple) -> None:
    for kind, name, amount in rows:
        await owner.execute(
            "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
            " values ($1, $2, $3, $4, $5)",
            receipt,
            user,
            kind,
            name,
            amount,
        )


async def _staple(owner: asyncpg.Connection, user: UUID, title: str, offer: str | None) -> None:
    """A product bought on four days of the last month, with an offer seen two days ago."""
    ids = secrets.randbelow(10**9) + 10**9
    await owner.execute(
        "insert into product (webshop_id, hq_id, title, brand, sales_unit_size, image_url,"
        " fetched_at, was_cents, now_cents) values ($1, $1, $2, 'AH', '1 l', null, $3, 200, 150)",
        ids,
        title,
        MONDAY_MORNING - timedelta(days=2),
    )
    await owner.execute("update product set offer = $2::jsonb where webshop_id = $1", ids, offer)
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $1, now())", ids
    )
    for days_ago in (3, 10, 17, 24):
        receipt = await _receipt(owner, user, MONDAY_MORNING - timedelta(days=days_ago))
        await owner.execute(
            "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
            " amount_cents) values ($1, $2, 1, $3, $4, 1, 200)",
            receipt,
            user,
            ids,
            title,
        )


def _national(label: str) -> str:
    return json.dumps({"kind": "NATIONAL", "title": "Offer", "description": label})


async def test_the_weekly_summary_adds_savings_and_staples_on_offer(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, monthly_enabled=False)
    receipt = await _receipt(owner, user, datetime(2026, 11, 17, 12, tzinfo=UTC), total=5000)
    await _discount(
        owner,
        receipt,
        user,
        ("BONUS", "AH MELK", -300),
        ("BONUS", "BIO PREMIUM", -100),
        ("BBOX", "KAAS", -50),
    )
    for n in range(4):
        await _staple(owner, user, f"Product {n}", _national(f"{n}0% korting"))
    await _staple(owner, user, "Zonder aanbieding", None)

    await notifier.run_pass(MONDAY_MORNING)
    [(_, _, body)] = fake_apprise.sent
    assert "Discounts saved you €4,50 (Bonus €3,00, Bonus Box €0,50, Premium €1,00)." in body
    [offers] = [line for line in body.splitlines() if line.startswith("On offer this week:")]
    assert offers.count("korting") == 3 and "Zonder" not in offers
    assert body.endswith("Open Bonnetje: http://localhost:8000/")


async def test_a_summary_leaves_out_empty_savings_and_offers(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, monthly_enabled=False)
    await _receipt(owner, user, datetime(2026, 11, 17, 12, tzinfo=UTC), total=5000)
    await notifier.run_pass(MONDAY_MORNING)
    [(_, _, body)] = fake_apprise.sent
    assert "saved you" not in body and "On offer" not in body


async def test_the_weekly_summary_waits_for_its_weekday_and_hour(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(
        make_user, owner, weekly_weekday=3, summary_hour=18, sent_ago=timedelta(days=2)
    )
    await _weeks(owner, user)
    # The last summary went out on Saturday, after the Thursday 18:00 slot; the next slot is
    # the coming Thursday.
    await notifier.run_pass(MONDAY_MORNING)
    await notifier.run_pass(datetime(2026, 11, 26, 17, 59, tzinfo=AMSTERDAM))
    assert fake_apprise.sent == []
    await notifier.run_pass(datetime(2026, 11, 26, 18, 0, tzinfo=AMSTERDAM))
    assert len(fake_apprise.sent) == 1


async def test_a_new_subscriber_does_not_get_last_weeks_summary_at_once(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, sent_ago=timedelta(hours=0))
    await _weeks(owner, user)
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []


async def test_the_monthly_summary_is_optional(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, weekly_enabled=False)
    await _weeks(owner, user)
    first_of_december = datetime(2026, 12, 1, 9, 0, tzinfo=AMSTERDAM)
    await notifier.run_pass(first_of_december)
    assert fake_apprise.sent == []

    await owner.execute(
        "update notification_setting set monthly_enabled = true where user_id = $1", user
    )
    await notifier.run_pass(first_of_december)
    [(_, title, body)] = fake_apprise.sent
    assert title == "Bonnetje: your November"
    assert "You spent €250,00 last month" in body
    await notifier.run_pass(first_of_december + timedelta(days=1))
    assert len(fake_apprise.sent) == 1


async def test_a_summary_without_receipts_is_skipped_and_marked(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []
    async with user_session(user) as session:
        setting = await session.get(NotificationSetting, user)
        assert setting is not None and setting.weekly_sent_at >= MONDAY_MORNING


async def test_a_summary_ignores_receipts_excluded_from_statistics(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await _receipt(owner, user, datetime(2026, 11, 17, 12, tzinfo=UTC), total=5000)
    await owner.execute("update receipt set excluded = true where user_id = $1", user)
    await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.sent == []
    async with user_session(user) as session:
        setting = await session.get(NotificationSetting, user)
        assert setting is not None and setting.weekly_sent_at >= MONDAY_MORNING


async def test_every_url_gets_the_message_and_one_accepting_is_enough(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, URL, "ntfy://fail-tok", "tgram://tok-2/chat")
    await quiet(owner, user)
    await link(owner, user, "needs_relink")
    await notifier.run_pass(MONDAY_MORNING)
    assert sorted(url for url, _, _ in fake_apprise.sent) == [URL, "tgram://tok-2/chat"]
    assert len(fake_apprise.attempts) == 3
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=1))
    assert len(fake_apprise.attempts) == 3


async def test_an_undelivered_message_is_retried_after_an_hour_not_every_pass(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, "ntfy://fail-only")
    await quiet(owner, user)
    await link(owner, user, "needs_relink")

    await notifier.run_pass(MONDAY_MORNING)
    await notifier.run_pass(MONDAY_MORNING + timedelta(minutes=30))
    assert len(fake_apprise.attempts) == 1
    await notifier.run_pass(MONDAY_MORNING + RETRY_AFTER)
    assert len(fake_apprise.attempts) == 2

    await owner.execute(
        "update notification_target set url_enc = $2 where user_id = $1", user, encrypt(URL)
    )
    await notifier.run_pass(MONDAY_MORNING + 2 * RETRY_AFTER)
    assert len(fake_apprise.sent) == 1
    await notifier.run_pass(MONDAY_MORNING + 5 * RETRY_AFTER)
    assert len(fake_apprise.sent) == 1


async def test_a_test_message_is_sent_and_recorded(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner, URL, "ntfy://fail-broken")
    await quiet(owner, user)
    await owner.execute(
        "update notification_target set test_requested_at = now() where user_id = $1", user
    )

    await notifier.run_pass(MONDAY_MORNING)

    assert [(url, title) for url, title, _ in fake_apprise.sent] == [
        (URL, "Bonnetje: test message")
    ]
    async with user_session(user) as session:
        targets = (
            await session.scalars(
                select(NotificationTarget).order_by(
                    NotificationTarget.created_at, NotificationTarget.id
                )
            )
        ).all()
    assert [t.test_ok for t in targets] == [True, False]
    assert all(t.test_requested_at is None and t.tested_at is not None for t in targets)


async def test_a_test_asked_for_again_while_sending_stays_pending(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await owner.execute(
        "update notification_target set test_requested_at = now() where user_id = $1", user
    )

    async def send_while_asked_again(url: str, title: str, body: str, allow_private: bool) -> bool:
        await owner.execute(
            "update notification_target set test_requested_at = now() + interval '1 second'"
            " where user_id = $1",
            user,
        )
        return True

    monkeypatch.setattr(service, "send", send_while_asked_again)
    await notifier.run_pass(MONDAY_MORNING)
    pending = await owner.fetchval(
        "select test_requested_at is not null from notification_target where user_id = $1", user
    )
    assert pending is True


async def test_a_test_of_a_target_that_cannot_be_decrypted_fails(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await owner.execute(
        "update notification_target set url_enc = 'not-a-token', test_requested_at = now()"
        " where user_id = $1",
        user,
    )
    await notifier.run_pass(MONDAY_MORNING)
    row = await owner.fetchrow(
        "select test_requested_at, test_ok from notification_target where user_id = $1", user
    )
    assert row is not None
    assert row["test_requested_at"] is None and row["test_ok"] is False


async def test_the_pass_is_skipped_while_another_worker_runs_it(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await link(owner, user, "needs_relink")
    async with named_lock(NOTIFY_LOCK):
        await notifier.run_pass(MONDAY_MORNING)
    assert fake_apprise.attempts == []
    await notifier.run_pass(MONDAY_MORNING)
    assert len(fake_apprise.sent) == 1


async def test_a_new_hour_does_not_send_the_same_week_again(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
) -> None:
    user = await subscriber(make_user, owner)
    await _weeks(owner, user)
    await notifier.run_pass(MONDAY_MORNING)
    assert len(fake_apprise.sent) == 1
    await owner.execute(
        "update notification_setting set summary_hour = 20 where user_id = $1", user
    )
    await notifier.run_pass(MONDAY_MORNING.replace(hour=20))
    await notifier.run_pass(MONDAY_MORNING + timedelta(days=1))
    assert len(fake_apprise.sent) == 1
    await notifier.run_pass(MONDAY_MORNING.replace(hour=20) + timedelta(days=7))
    assert len(fake_apprise.sent) == 2


def test_a_summary_is_due_once_per_period() -> None:
    monday_8 = datetime(2026, 11, 23, 8, tzinfo=AMSTERDAM)
    # Sent at 08:00, then the hour moved to 20:00 the same day: the same week, not due.
    assert not summary_due("week", monday_8, monday_8.replace(hour=20))
    # Last sent the week before: due.
    assert summary_due("week", monday_8 - timedelta(days=7), monday_8.replace(hour=20))
    # Sent after the slot: not due.
    assert not summary_due("week", monday_8 + timedelta(hours=1), monday_8)
    first = datetime(2026, 12, 1, 8, tzinfo=AMSTERDAM)
    assert not summary_due("month", first, first.replace(hour=20))
    assert summary_due("month", first - timedelta(days=30), first)


async def test_the_kill_switch_stops_everything(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    fake_apprise: type[FakeApprise],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BONNETJE_NOTIFICATIONS_ENABLED", "false")
    get_settings.cache_clear()
    user = await subscriber(make_user, owner)
    await link(owner, user, "needs_relink")
    await owner.execute("update notification_target set test_requested_at = now()")
    await Notifier(get_settings()).run_pass(MONDAY_MORNING)
    assert fake_apprise.attempts == []


async def test_urls_never_reach_the_logs(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    user = await subscriber(make_user, owner, "ntfy://raise-tok3n", "ntfy://fail-tok3n")
    await quiet(owner, user)
    await link(owner, user, "needs_relink")
    await notifier.run_pass(MONDAY_MORNING)
    assert "not delivered" in caplog.text
    assert "tok3n" not in caplog.text
    assert "RuntimeError" in caplog.text


async def test_a_target_that_cannot_be_decrypted_is_skipped_for_that_user_only(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    notifier: Notifier,
    fake_apprise: type[FakeApprise],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = await subscriber(make_user, owner, "ntfy://broken-user")
    fine = await subscriber(make_user, owner, "ntfy://fine-user")
    for user in (broken, fine):
        await quiet(owner, user)
        await link(owner, user, "needs_relink")
    await owner.execute(
        "update notification_target set url_enc = 'not-a-token' where user_id = $1", broken
    )
    await notifier.run_pass(MONDAY_MORNING)
    assert [url for url, _, _ in fake_apprise.sent] == ["ntfy://fine-user"]


@pytest.fixture
def ah_steps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the worker's catalogue crawl and similar-products steps, which call AH.

    :return: The names of the steps that ran, in order.
    """
    steps: list[str] = []

    async def crawl(settings: Settings, now: datetime) -> None:
        steps.append("crawl")

    async def similar(settings: Settings) -> int:
        steps.append("similar")
        return 0

    monkeypatch.setattr(worker, "run_daily_slice", crawl)
    monkeypatch.setattr(worker, "run_similar", similar)
    return steps


async def test_the_worker_sends_notifications_after_its_jobs(
    make_user: MakeUser,
    owner: asyncpg.Connection,
    fake_apprise: type[FakeApprise],
    ah_steps: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await subscriber(make_user, owner)
    await quiet(owner, user)
    await link(owner, user, "needs_relink")
    monkeypatch.setattr(worker, "_now", lambda: MONDAY_MORNING)
    await worker.run_worker(get_settings(), once=True)
    assert len(fake_apprise.sent) == 1
    assert ah_steps == ["crawl", "similar"]


async def test_a_failing_notification_pass_does_not_break_the_worker(
    owner: asyncpg.Connection, ah_steps: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(self: Notifier, now: datetime) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(Notifier, "run_pass", boom)
    monkeypatch.setattr(worker, "_now", lambda: MONDAY_MORNING)
    await worker.run_worker(get_settings(), once=True)


def test_weekly_slots() -> None:
    monday_8 = datetime(2026, 11, 23, 8, tzinfo=AMSTERDAM)
    assert last_weekly_slot(monday_8, 0, 8) == monday_8
    assert last_weekly_slot(monday_8 - timedelta(minutes=1), 0, 8) == monday_8 - timedelta(days=7)
    assert last_weekly_slot(monday_8, 6, 20) == datetime(2026, 11, 22, 20, tzinfo=AMSTERDAM)


def test_monthly_slots() -> None:
    assert last_monthly_slot(datetime(2026, 12, 1, 7, tzinfo=AMSTERDAM), 8) == datetime(
        2026, 11, 1, 8, tzinfo=AMSTERDAM
    )
    assert last_monthly_slot(datetime(2026, 1, 15, 7, tzinfo=AMSTERDAM), 8) == datetime(
        2026, 1, 1, 8, tzinfo=AMSTERDAM
    )
    assert last_monthly_slot(datetime(2026, 1, 1, 7, tzinfo=AMSTERDAM), 8) == datetime(
        2025, 12, 1, 8, tzinfo=AMSTERDAM
    )
