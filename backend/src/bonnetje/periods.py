"""Calendar periods in Europe/Amsterdam: weeks (Monday to Sunday), months and years."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

AMSTERDAM = ZoneInfo("Europe/Amsterdam")

type PeriodKind = Literal["week", "month", "year"]


@dataclass(frozen=True)
class Period:
    """A period of whole Amsterdam days. Both start and end are included."""

    kind: PeriodKind
    start: date
    end: date


def week_start(d: date) -> date:
    """Return the Monday of the week holding a day.

    :param d: The day.
    :return: The Monday on or before d.
    """
    return d - timedelta(days=d.weekday())


def period_for(kind: PeriodKind, day: date) -> Period:
    """Return the week, month or year holding a day.

    :param kind: The kind of period.
    :param day: Any day inside the period.
    :return: The period.
    """
    if kind == "week":
        start = week_start(day)
        return Period(kind, start, start + timedelta(days=6))
    if kind == "month":
        start = day.replace(day=1)
        following = (
            date(day.year + 1, 1, 1) if day.month == 12 else start.replace(month=day.month + 1)
        )
        return Period(kind, start, following - timedelta(days=1))
    return Period(kind, date(day.year, 1, 1), date(day.year, 12, 31))


def previous_periods(p: Period, n: int) -> list[Period]:
    """Return the periods of the same kind just before a period.

    :param p: The period to count back from.
    :param n: How many periods to return.
    :return: n periods, newest first.
    """
    periods: list[Period] = []
    current = p
    for _ in range(n):
        current = period_for(current.kind, current.start - timedelta(days=1))
        periods.append(current)
    return periods


def amsterdam_range(start: date, end: date) -> tuple[datetime, datetime]:
    """Turn inclusive Amsterdam days into a range of UTC times.

    :param start: The first day.
    :param end: The last day, included.
    :return: (from, until) in UTC, where from is included and until is not: midnight in
        Amsterdam at the start of start, and at the start of the day after end.
    :raises OverflowError: When a bound falls outside the dates Python can hold, for
        start 0001-01-01 or end 9999-12-31.
    """
    lower = datetime.combine(start, time(), AMSTERDAM).astimezone(UTC)
    upper = datetime.combine(end + timedelta(days=1), time(), AMSTERDAM).astimezone(UTC)
    return lower, upper
