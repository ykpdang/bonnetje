"""The plain text of the weekly and monthly summaries.

A summary covers the last whole week (Monday to Sunday) or calendar month before today, for
the user's own receipts. It has the total against a usual one, the budget pace when the user
has a budget, what discounts saved, the top findings of bonnetje.analytics, up to
MAX_OFFERS staples on offer now, and a link to the app. Empty sections are left out.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.analytics import config
from bonnetje.analytics.anomalies import (
    AnalyticsInput,
    history_periods,
    history_start,
    run_detectors,
)
from bonnetje.api import schemas
from bonnetje.api.routes.budgets import compute_pace
from bonnetje.db.models import Receipt
from bonnetje.insights.offers import staple_offers
from bonnetje.insights.savings import savings_totals
from bonnetje.lines import counted, load_lines, load_receipts
from bonnetje.periods import AMSTERDAM, Period, period_for, week_start

type Kind = Literal["week", "month"]

MAX_OVER_BUDGET = 3
MAX_OFFERS = 3
SAVINGS_LABELS = {
    "bonus": "Bonus",
    "bonus_box": "Bonus Box",
    "premium": "Premium",
    "receipt": "receipt discounts",
    "other": "other",
}


@dataclass(frozen=True)
class Summary:
    """A message to send: a title and a plain text body."""

    title: str
    body: str


def euros(cents: int) -> str:
    """Write an amount the Dutch way.

    :param cents: The amount in cents.
    :return: Like "€1.234,50" or "-€0,05".
    """
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(cents), 100)
    return f"{sign}€{whole:,}".replace(",", ".") + f",{rest:02d}"


def _day(day: date) -> str:
    return f"{day.day} {day:%b}"


def summary_period(kind: Kind, today: date) -> Period:
    """Return the week or month a summary sent today covers.

    :param kind: "week" or "month".
    :param today: Today in Amsterdam.
    :return: The last whole Monday to Sunday week, or calendar month, before today.
    """
    if kind == "week":
        return period_for("week", week_start(today) - timedelta(days=1))
    return period_for("month", today.replace(day=1) - timedelta(days=1))


def describe(finding: schemas.Finding) -> str:
    """Write a finding as one plain sentence.

    :param finding: The finding.
    :return: The sentence.
    """
    if isinstance(finding, schemas.SpendUp):
        text = f"Spending was {euros(finding.total_cents)}, usually {euros(finding.usual_cents)}"
        if finding.drivers:
            names = " and ".join(driver.group.name for driver in finding.drivers)
            text += f", mostly on {names}"
        return text
    if isinstance(finding, schemas.CategorySpike):
        text = (
            f"{finding.group.name} cost {euros(finding.current_cents)},"
            f" usually {euros(finding.usual_cents)}"
        )
        if finding.top_product is not None:
            text += f", mainly {finding.top_product.title}"
        return text
    if isinstance(finding, schemas.PriceRise):
        return (
            f"{finding.title} now costs {euros(finding.now_cents)} per {finding.unit},"
            f" up from {euros(finding.before_cents)}"
        )
    if isinstance(finding, schemas.Switched):
        return f"You switched from {finding.from_title} to {finding.to_title}"
    if isinstance(finding, schemas.StapleLapsed):
        return (
            f"{finding.title} is usually bought every {finding.usual_days} days,"
            f" last bought {_day(finding.last_bought)}"
        )
    return (
        f"{finding.title} is new on your list: bought {finding.times} times"
        f" in {finding.weeks_window} weeks"
    )


async def _budget_lines(
    session: AsyncSession, user_id: UUID, kind: Kind, period: Period, today: date
) -> list[str]:
    month = period if kind == "month" else period_for("month", today)
    pace = await compute_pace(session, user_id, [user_id], None, month, today)
    if pace.budget_cents is None and not pace.categories:
        return []
    name = f"{month.start:%B}"
    lines: list[str] = []
    if pace.budget_cents is not None:
        budget = pace.budget_cents
        if pace.method == "complete":
            left = budget - pace.spent_cents
            outcome = f"{euros(left)} left" if left >= 0 else f"over by {euros(-left)}"
            lines.append(
                f"Budget for {name}: spent {euros(pace.spent_cents)} of {euros(budget)}, {outcome}."
            )
        else:
            text = f"Budget for {name} so far: spent {euros(pace.spent_cents)} of {euros(budget)}"
            if pace.projected_cents is not None:
                text += f", on track for {euros(pace.projected_cents)}"
                if pace.projected_cents > budget:
                    text += f" ({euros(pace.projected_cents - budget)} over)"
            lines.append(text + ".")
    over = [
        category
        for category in pace.categories
        if (category.projected_cents or category.spent_cents) > category.budget_cents
    ]
    for category in over[:MAX_OVER_BUDGET]:
        label = category.name or "A category"
        lines.append(
            f"{label} is over its budget: {euros(category.spent_cents)}"
            f" of {euros(category.budget_cents)}."
        )
    return lines


async def _savings_line(
    session: AsyncSession, user_id: UUID, kind: Kind, period: Period
) -> str | None:
    totals = await savings_totals(session, [user_id], period.start, period.end)
    if totals.saved_cents <= 0:
        return None
    parts = [
        f"{SAVINGS_LABELS[item.kind]} {euros(item.saved_cents)}"
        for item in totals.kinds
        if item.saved_cents > 0
    ]
    return f"Discounts saved you {euros(totals.saved_cents)} ({', '.join(parts)})."


async def _offer_line(session: AsyncSession, user_id: UUID, now: datetime) -> str | None:
    offers, _ = await staple_offers(session, user_id, [user_id], now)
    if not offers:
        return None
    names = [
        f"{offer.title} ({offer.label})" if offer.label else offer.title
        for offer in offers[:MAX_OFFERS]
    ]
    return "On offer this week: " + ", ".join(names) + "."


async def build_summary(
    session: AsyncSession, user_id: UUID, kind: Kind, now: datetime, public_url: str
) -> Summary | None:
    """Write the weekly or monthly summary of a user's own spending.

    :param session: A session for that user.
    :param user_id: The user.
    :param kind: "week" or "month".
    :param now: The current time, timezone-aware.
    :param public_url: BONNETJE_PUBLIC_URL, the link at the end.
    :return: The summary; None when the user has no receipts at all.
    :raises OverflowError: When the history does not fit in a timestamp.
    """
    today = now.date()
    first_at = await session.scalar(
        select(func.min(Receipt.purchased_at)).where(Receipt.user_id == user_id, counted())
    )
    if first_at is None:
        return None
    first_day = first_at.astimezone(AMSTERDAM).date()
    period = summary_period(kind, today)
    start = history_start(period)
    lines = await load_lines(session, [user_id], start, period.end, user_id)
    receipts = await load_receipts(session, [user_id], start, period.end)

    totals: dict[date, int] = {}
    for receipt in receipts:
        key = period_for(kind, receipt.purchased_at.astimezone(AMSTERDAM).date()).start
        totals[key] = totals.get(key, 0) + receipt.total_cents
    spent = totals.get(period.start, 0)
    history = [p for p in history_periods(period) if p.start >= first_day]

    if kind == "week":
        title = f"Bonnetje: your week of {_day(period.start)} to {_day(period.end)}"
        label = "week"
    else:
        title = f"Bonnetje: your {period.start:%B}"
        label = "month"
    text = [f"You spent {euros(spent)} last {label}"]
    if len(history) >= config.MIN_HISTORY_PERIODS[kind]:
        usual = round(median(totals.get(p.start, 0) for p in history))
        text[0] += f", usually {euros(usual)}"
        if usual > 0:
            change = round((spent - usual) * 100 / usual)
            text[0] += f" ({change:+d}%)"
    text[0] += "."
    text += await _budget_lines(session, user_id, kind, period, today)

    savings_line = await _savings_line(session, user_id, kind, period)
    if savings_line is not None:
        text.append(savings_line)

    findings = run_detectors(AnalyticsInput(period, lines, receipts, first_day, today=today))
    if findings:
        text.append("")
        text.append("Worth a look:")
        text += [f"- {describe(finding)}" for finding in findings]
    offer_line = await _offer_line(session, user_id, now)
    if offer_line is not None:
        text += ["", offer_line]
    text += ["", f"Open Bonnetje: {public_url.rstrip('/')}/"]
    return Summary(title, "\n".join(text))
