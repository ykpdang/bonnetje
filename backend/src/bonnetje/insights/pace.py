"""How much a month will cost at the pace it is going, from how a usual month is spent.

A month's curve gives, for each day k, the share of the month's total spent by the end of
day k. Months differ in length, so curves are compared by the share of the month that has
passed: day 15 of a 30-day month is halfway, like day 15.5 of a 31-day month. The usual share
by a day is the median of the curves of up to MAX_HISTORY_MONTHS full months before the month.
With fewer than MIN_HISTORY_MONTHS such months, spending is taken to be even over the month,
so the share is the part of the month that has passed.

The projection is what was spent so far divided by the usual share by today. Early in a month
the share is small and the projection unsteady, so below MIN_SHARE there is none.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from math import floor
from statistics import median
from typing import Literal

from bonnetje.periods import Period, previous_periods

MIN_HISTORY_MONTHS = 6
MAX_HISTORY_MONTHS = 12
MIN_SHARE = 0.1

type Method = Literal["curve", "linear", "complete"]


@dataclass(frozen=True)
class Pace:
    """A month's spending so far and where it is heading.

    share is the part of a month's spending usually done by as_of; projected_cents is None
    when the month has not started or it is too early to tell. method is None when the month
    has not started.
    """

    spent_cents: int
    projected_cents: int | None
    share: float | None
    method: Method | None


def cumulative_shares(daily: Sequence[int]) -> list[float] | None:
    """Return the share of a month's total spent by the end of each day.

    :param daily: What was spent on each day of the month, the 1st first.
    :return: len(daily) + 1 shares: 0 before the 1st, then one per day, ending in 1; None
        when the month's total is not above 0.
    """
    total = sum(daily)
    if total <= 0:
        return None
    shares = [0.0]
    running = 0
    for cents in daily:
        running += cents
        shares.append(running / total)
    return shares


def share_at(curve: Sequence[float], fraction: float) -> float:
    """Return the share of a month's total spent when a part of the month has passed.

    :param curve: A month's shares from cumulative_shares.
    :param fraction: The part of the month that has passed, from 0 to 1.
    :return: The share, interpolated linearly between the ends of two days.
    """
    days = len(curve) - 1
    x = min(max(fraction, 0.0), 1.0) * days
    whole = min(floor(x), days - 1)
    rest = x - whole
    return curve[whole] + (curve[whole + 1] - curve[whole]) * rest


def typical_share(curves: Sequence[Sequence[float]], fraction: float) -> tuple[float, Method]:
    """Return the share of a month's spending usually done when a part of it has passed.

    :param curves: The curves of earlier months.
    :param fraction: The part of the month that has passed, from 0 to 1.
    :return: (share, "curve") from the median of the curves; (fraction, "linear") with fewer
        than MIN_HISTORY_MONTHS curves.
    """
    if len(curves) < MIN_HISTORY_MONTHS:
        return fraction, "linear"
    return float(median(share_at(curve, fraction) for curve in curves)), "curve"


def project(spent_cents: int, share: float) -> int | None:
    """Return what a month will cost if it goes on as usual.

    :param spent_cents: What was spent so far.
    :param share: The part of a month's spending usually done by now.
    :return: The spending divided by the share, rounded; None below MIN_SHARE.
    """
    if share < MIN_SHARE:
        return None
    return round(spent_cents / share)


def _days(p: Period) -> list[date]:
    return [p.start + timedelta(days=n) for n in range((p.end - p.start).days + 1)]


def month_pace(
    month: Period, as_of: date | None, daily_totals: Mapping[date, int], first_day: date | None
) -> Pace:
    """Work out a month's spending so far and its projection.

    :param month: The month.
    :param as_of: The last day of the month that counts, today for the current month;
        None when the month has not started.
    :param daily_totals: What was spent per Amsterdam day, covering the month and the
        MAX_HISTORY_MONTHS months before it; missing days spent nothing.
    :param first_day: The day of the scope's first purchase. Months that start before it
        are not full months and are left out of the history.
    :return: The pace.
    """
    if as_of is None:
        return Pace(0, None, None, None)
    spent = sum(daily_totals.get(day, 0) for day in _days(month) if day <= as_of)
    if as_of >= month.end:
        return Pace(spent, spent, 1.0, "complete")
    curves: list[list[float]] = []
    for earlier in previous_periods(month, MAX_HISTORY_MONTHS):
        if first_day is None or earlier.start < first_day:
            continue
        curve = cumulative_shares([daily_totals.get(day, 0) for day in _days(earlier)])
        if curve is not None:
            curves.append(curve)
    length = (month.end - month.start).days + 1
    fraction = ((as_of - month.start).days + 1) / length
    share, method = typical_share(curves, fraction)
    return Pace(spent, project(spent, share), share, method)
