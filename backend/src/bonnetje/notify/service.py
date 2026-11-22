"""The worker's notification pass: finds what each user should be told and sends it.

The pass runs inside the worker, never in a request. For each user that has a target it
checks, in order, a test message asked for in the app, an AH account that needs a relink, a
sync that failed several days in a row, the weekly summary and the monthly summary. A problem
is sent once and marked on the user's settings; the mark is cleared when the problem is gone,
so the next occurrence is sent again. A summary is sent at its scheduled moment, at most once
for each week or month it covers. When no target accepts a message nothing is marked, and the
same message is tried again an hour later.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from cryptography.fernet import InvalidToken
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.config import Settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import AhAccount, NotificationSetting, NotificationTarget, SyncJob
from bonnetje.notify.guard import UrlRefused, check_url, private_allowed
from bonnetje.notify.sender import send, url_kind
from bonnetje.notify.summary import Kind, build_summary, summary_period
from bonnetje.periods import AMSTERDAM
from bonnetje.sync.lock import LockBusy, named_lock

log = logging.getLogger("bonnetje.notify")

RETRY_AFTER = timedelta(hours=1)
NOTIFY_LOCK = "bonnetje-notify"
# A sync counts as failing when the last sync of each of this many days in a row failed.
FAILING_DAYS = 3
FAILING_MAX_SPAN_DAYS = 4
FAILING_LOOKBACK_JOBS = 30

TEST_TITLE = "Bonnetje: test message"
TEST_BODY = "This is a test message from Bonnetje. Notifications are working."


@dataclass
class _Pending:
    """A message that is due. marks are the setting columns to set once it was delivered."""

    event: str
    title: str
    body: str
    marks: dict[str, Any] = field(default_factory=dict)


def last_weekly_slot(now: datetime, weekday: int, hour: int) -> datetime:
    """Return the latest scheduled moment of the weekly summary that is not after now.

    :param now: The current time in Amsterdam.
    :param weekday: The weekday it goes out on, 0 for Monday.
    :param hour: The hour it goes out at.
    :return: That day at that hour, in Amsterdam.
    """
    today = now.date()
    day = today - timedelta(days=(today.weekday() - weekday) % 7)
    slot = datetime.combine(day, time(hour), AMSTERDAM)
    return slot if slot <= now else slot - timedelta(days=7)


def last_monthly_slot(now: datetime, hour: int) -> datetime:
    """Return the latest scheduled moment of the monthly summary that is not after now.

    :param now: The current time in Amsterdam.
    :param hour: The hour it goes out at.
    :return: The 1st of a month at that hour, in Amsterdam.
    """
    first = now.date().replace(day=1)
    slot = datetime.combine(first, time(hour), AMSTERDAM)
    if slot > now:
        slot = datetime.combine((first - timedelta(days=1)).replace(day=1), time(hour), AMSTERDAM)
    return slot


def summary_due(kind: Kind, sent_at: datetime, slot: datetime) -> bool:
    """Say whether a summary is due at its latest scheduled moment.

    It is due when it was last sent before that moment, and a summary sent then would cover a
    different week or month than the last one sent. So moving the schedule never sends the
    same period twice, and a summary that is due but not yet delivered stays due.

    :param kind: "week" or "month".
    :param sent_at: When the last summary of this kind was sent.
    :param slot: The latest scheduled moment, in Amsterdam.
    :return: True when the summary should go out now.
    """
    sent_on = sent_at.astimezone(AMSTERDAM).date()
    return sent_at < slot and summary_period(kind, slot.date()) != summary_period(kind, sent_on)


async def _failing(session: AsyncSession) -> bool:
    """Say whether the last sync of each of the latest FAILING_DAYS days failed."""
    rows = (
        await session.execute(
            select(SyncJob.state, SyncJob.finished_at)
            .where(SyncJob.finished_at.is_not(None))
            .order_by(SyncJob.finished_at.desc())
            .limit(FAILING_LOOKBACK_JOBS)
        )
    ).all()
    last_of_day: dict[date, str] = {}
    for state, finished_at in rows:
        if finished_at is not None:
            last_of_day.setdefault(finished_at.astimezone(AMSTERDAM).date(), state)
    days = list(last_of_day)[:FAILING_DAYS]
    return (
        len(days) == FAILING_DAYS
        and all(last_of_day[day] == "failed" for day in days)
        and (days[0] - days[-1]).days <= FAILING_MAX_SPAN_DAYS
    )


async def ensure_setting(session: AsyncSession, user_id: UUID) -> NotificationSetting:
    """Return the user's notification settings, creating them with the defaults when missing.

    :param session: A session for that user.
    :param user_id: The user.
    :return: The settings row.
    """
    await session.execute(
        insert(NotificationSetting).values(user_id=user_id).on_conflict_do_nothing()
    )
    setting = await session.get(NotificationSetting, user_id, populate_existing=True)
    assert setting is not None
    return setting


class Notifier:
    """Runs the notification pass and remembers which sends failed lately.

    :param settings: The app settings. The worker replaces them with the settings in force
        before each pass.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._retry_after: dict[tuple[UUID, str], datetime] = {}

    async def run_pass(self, now: datetime) -> None:
        """Send what is due to every user with a target. Does nothing when notifications are off.

        The pass holds the lock NOTIFY_LOCK, and is skipped when another worker process holds
        it, so no message goes out twice. A failure for one user is logged and does not stop
        the others.

        :param now: The current time in Amsterdam.
        """
        if not self.settings.notifications_enabled:
            return
        try:
            async with named_lock(NOTIFY_LOCK):
                await self._run_pass(now)
        except LockBusy:
            log.info("another worker is sending notifications; skipping this pass")

    async def _run_pass(self, now: datetime) -> None:
        async with system_session() as session:
            user_ids = list(
                (await session.execute(text("select bonnetje_notification_user_ids()"))).scalars()
            )
        for user_id in user_ids:
            try:
                await self._notify_user(user_id, now.astimezone(AMSTERDAM))
            except Exception:
                log.exception("notifications for user %s failed", user_id)

    def _ready(self, user_id: UUID, event: str, now: datetime) -> bool:
        return self._retry_after.get((user_id, event), now) <= now

    async def _due(
        self, session: AsyncSession, user_id: UUID, setting: NotificationSetting, now: datetime
    ) -> list[_Pending]:
        """Find the messages that are due, and clear the marks of problems that are gone."""
        pending: list[_Pending] = []
        link = self.settings.public_url.rstrip("/") + "/"
        account = await session.get(AhAccount, user_id)
        needs_relink = account is not None and account.status == "needs_relink"

        if not needs_relink:
            setting.relink_notified_at = None
        elif (
            setting.notify_relink
            and setting.relink_notified_at is None
            and self._ready(user_id, "relink", now)
        ):
            pending.append(
                _Pending(
                    "relink",
                    "Bonnetje: link your AH account again",
                    "Your Albert Heijn login no longer works, so Bonnetje cannot read new"
                    f" receipts. Link your account again to carry on.\n\nOpen Bonnetje: {link}",
                    {"relink_notified_at": now},
                )
            )

        failing = account is not None and account.status == "ok" and await _failing(session)
        if not failing:
            setting.failing_notified_at = None
        elif (
            account is not None
            and setting.notify_sync_failing
            and setting.failing_notified_at is None
            and self._ready(user_id, "failing", now)
        ):
            reason = (
                f" The last error was: {account.last_sync_error}."
                if account.last_sync_error
                else ""
            )
            pending.append(
                _Pending(
                    "failing",
                    "Bonnetje: syncing keeps failing",
                    f"Syncing your receipts failed on {FAILING_DAYS} days in a row.{reason}"
                    f"\n\nOpen Bonnetje: {link}",
                    {"failing_notified_at": now},
                )
            )

        weekly_slot = last_weekly_slot(now, setting.weekly_weekday, setting.summary_hour)
        if (
            setting.weekly_enabled
            and summary_due("week", setting.weekly_sent_at, weekly_slot)
            and self._ready(user_id, "weekly", now)
        ):
            pending += await self._summary(
                session, user_id, "week", now, "weekly", {"weekly_sent_at": now}
            )
        monthly_slot = last_monthly_slot(now, setting.summary_hour)
        if (
            setting.monthly_enabled
            and summary_due("month", setting.monthly_sent_at, monthly_slot)
            and self._ready(user_id, "monthly", now)
        ):
            pending += await self._summary(
                session, user_id, "month", now, "monthly", {"monthly_sent_at": now}
            )
        return pending

    async def _summary(
        self,
        session: AsyncSession,
        user_id: UUID,
        kind: Kind,
        now: datetime,
        event: str,
        marks: dict[str, Any],
    ) -> list[_Pending]:
        summary = await build_summary(session, user_id, kind, now, self.settings.public_url)
        if summary is None:
            # Nothing to report yet; skip this round without sending.
            await session.execute(
                update(NotificationSetting)
                .where(NotificationSetting.user_id == user_id)
                .values(**marks)
            )
            return []
        return [_Pending(event, summary.title, summary.body, marks)]

    async def _deliver(self, urls: list[str], title: str, body: str, allow_private: bool) -> bool:
        """Send to each URL that still passes the address check; True if any accepted."""
        delivered = False
        for url in urls:
            try:
                await check_url(url, allow_private)
            except UrlRefused as refused:
                log.warning("a %s notification was refused (%s)", url_kind(url), refused.code)
                continue
            delivered = await send(url, title, body, allow_private) or delivered
        return delivered

    async def _notify_user(self, user_id: UUID, now: datetime) -> None:
        async with user_session(user_id) as session:
            setting = await ensure_setting(session, user_id)
            targets = list(
                await session.scalars(
                    select(NotificationTarget).order_by(
                        NotificationTarget.created_at, NotificationTarget.id
                    )
                )
            )
            urls: dict[UUID, str] = {}
            for target in targets:
                try:
                    urls[target.id] = decrypt(target.url_enc)
                except InvalidToken:
                    log.warning("a notification target of user %s cannot be decrypted", user_id)
                    if target.test_requested_at is not None:
                        # The test can never go out; answer it as failed.
                        target.test_requested_at = None
                        target.tested_at = now
                        target.test_ok = False
            if not urls:
                return
            allow_private = await private_allowed(session, user_id, self.settings)
            tests = [
                (t.id, t.test_requested_at)
                for t in targets
                if t.test_requested_at is not None and t.id in urls
            ]
            pending = await self._due(session, user_id, setting, now)

        for target_id, requested_at in tests:
            ok = await self._deliver([urls[target_id]], TEST_TITLE, TEST_BODY, allow_private)
            async with user_session(user_id) as session:
                # A test asked for again while this one was being sent stays pending.
                await session.execute(
                    update(NotificationTarget)
                    .where(
                        NotificationTarget.id == target_id,
                        NotificationTarget.test_requested_at <= requested_at,
                    )
                    .values(test_requested_at=None, tested_at=now, test_ok=ok)
                )
        for item in pending:
            if await self._deliver(list(urls.values()), item.title, item.body, allow_private):
                self._retry_after.pop((user_id, item.event), None)
                async with user_session(user_id) as session:
                    await session.execute(
                        update(NotificationSetting)
                        .where(NotificationSetting.user_id == user_id)
                        .values(**item.marks)
                    )
            else:
                self._retry_after[(user_id, item.event)] = now + RETRY_AFTER
                log.warning("the %s notification of user %s was not delivered", item.event, user_id)
