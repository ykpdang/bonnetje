"""The projection of a month's spending to its end."""

from datetime import date, timedelta

import pytest

from bonnetje.insights.pace import (
    cumulative_shares,
    month_pace,
    project,
    share_at,
    typical_share,
)
from bonnetje.periods import period_for, previous_periods

NOVEMBER = period_for("month", date(2026, 11, 1))


def test_cumulative_shares_run_from_zero_to_one() -> None:
    assert cumulative_shares([100, 0, 100, 0]) == [0.0, 0.5, 0.5, 1.0, 1.0]


def test_month_without_spending_has_no_curve() -> None:
    assert cumulative_shares([0, 0, 0]) is None
    assert cumulative_shares([100, -100]) is None


def test_share_at_interpolates_between_days() -> None:
    curve = [0.0, 0.5, 0.5, 1.0, 1.0]
    assert share_at(curve, 0.25) == 0.5
    assert share_at(curve, 0.125) == 0.25
    assert share_at(curve, 0.625) == 0.75
    assert share_at(curve, 1.0) == 1.0
    assert share_at(curve, 0.0) == 0.0


def test_typical_share_is_the_median_of_the_months() -> None:
    front = [0.0, 1.0, 1.0]
    back = [0.0, 0.0, 1.0]
    even = [0.0, 0.5, 1.0]
    curves = [front, front, front, back, back, even, even]
    assert typical_share(curves, 0.5) == (0.5, "curve")
    assert typical_share([front, front, front, front, back, back], 0.5) == (1.0, "curve")


def test_short_history_falls_back_to_linear() -> None:
    assert typical_share([[0.0, 1.0, 1.0]] * 5, 0.25) == (0.25, "linear")


def test_project_scales_spending_by_the_share() -> None:
    assert project(30000, 0.5) == 60000
    assert project(10000, 0.3) == 33333
    # Too early in the month to tell.
    assert project(5000, 0.05) is None


def _daily(month_start: date, length: int, by_day: dict[int, int]) -> dict[date, int]:
    return {month_start + timedelta(days=day - 1): cents for day, cents in by_day.items()}


def _history(months: int, by_day: dict[int, int]) -> dict[date, int]:
    totals: dict[date, int] = {}
    for p in previous_periods(NOVEMBER, months):
        totals.update(_daily(p.start, (p.end - p.start).days + 1, by_day))
    return totals


def test_big_shop_on_the_first_projects_little_more() -> None:
    # Every month most is spent on the 1st and a little on the 20th.
    totals = _history(12, {1: 40000, 20: 10000})
    totals[date(2026, 11, 1)] = 42000
    pace = month_pace(NOVEMBER, date(2026, 11, 5), totals, date(2024, 1, 1))
    assert pace.method == "curve"
    assert pace.spent_cents == 42000
    assert pace.share == pytest.approx(0.8)
    assert pace.projected_cents == 52500


def test_linear_when_history_is_short() -> None:
    totals = _history(3, {1: 40000, 20: 10000})
    totals[date(2026, 11, 3)] = 15000
    totals[date(2026, 11, 14)] = 15000
    pace = month_pace(NOVEMBER, date(2026, 11, 15), totals, date(2026, 8, 1))
    assert pace.method == "linear"
    assert pace.share == 0.5
    assert pace.projected_cents == 60000


def test_months_before_the_first_purchase_are_not_history() -> None:
    totals = _history(12, {1: 40000, 20: 10000})
    totals[date(2026, 11, 14)] = 30000
    # The first purchase was in June, so July to October make only four full months.
    pace = month_pace(NOVEMBER, date(2026, 11, 15), totals, date(2026, 6, 10))
    assert pace.method == "linear"


def test_months_of_other_lengths_compare_by_share_of_the_month() -> None:
    # Spending spread evenly over each day of every month.
    totals: dict[date, int] = {}
    for p in previous_periods(NOVEMBER, 12):
        day = p.start
        while day <= p.end:
            totals[day] = 1000
            day += timedelta(days=1)
    totals[date(2026, 11, 10)] = 30000
    pace = month_pace(NOVEMBER, date(2026, 11, 15), totals, date(2024, 1, 1))
    assert pace.method == "curve"
    assert pace.share == pytest.approx(0.5)
    assert pace.projected_cents == 60000


def test_finished_month_is_complete() -> None:
    totals = {date(2026, 11, 3): 20000, date(2026, 11, 28): 5000}
    pace = month_pace(NOVEMBER, date(2026, 11, 30), totals, date(2026, 1, 1))
    assert pace.method == "complete"
    assert pace.projected_cents == 25000
    assert pace.share == 1.0


def test_month_not_started_has_no_projection() -> None:
    pace = month_pace(NOVEMBER, None, {}, date(2026, 1, 1))
    assert pace.spent_cents == 0
    assert pace.projected_cents is None
    assert pace.method is None


def test_too_early_has_no_projection() -> None:
    totals = _history(12, {28: 50000})
    totals[date(2026, 11, 1)] = 1000
    pace = month_pace(NOVEMBER, date(2026, 11, 2), totals, date(2024, 1, 1))
    assert pace.method == "curve"
    assert pace.projected_cents is None
