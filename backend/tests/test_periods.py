from datetime import UTC, date, datetime, timedelta

from bonnetje.periods import Period, amsterdam_range, period_for, previous_periods, week_start


def test_period_for_week_monday_start() -> None:
    period = period_for("week", date(2026, 11, 21))
    assert (period.start, period.end) == (date(2026, 11, 16), date(2026, 11, 22))
    assert period.kind == "week"


def test_week_start_of_monday_and_sunday() -> None:
    assert week_start(date(2026, 11, 16)) == date(2026, 11, 16)
    assert week_start(date(2026, 11, 22)) == date(2026, 11, 16)


def test_period_for_month_and_year() -> None:
    assert period_for("month", date(2028, 2, 10)) == Period(
        "month", date(2028, 2, 1), date(2028, 2, 29)
    )
    assert period_for("month", date(2026, 12, 31)) == Period(
        "month", date(2026, 12, 1), date(2026, 12, 31)
    )
    assert period_for("year", date(2026, 6, 1)) == Period(
        "year", date(2026, 1, 1), date(2026, 12, 31)
    )


def test_previous_periods_newest_first() -> None:
    previous = previous_periods(period_for("month", date(2026, 2, 14)), 3)
    assert [(p.start, p.end) for p in previous] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2025, 12, 1), date(2025, 12, 31)),
        (date(2025, 11, 1), date(2025, 11, 30)),
    ]
    assert previous_periods(period_for("week", date(2026, 11, 21)), 0) == []


def test_amsterdam_range_dst() -> None:
    start, end = amsterdam_range(date(2026, 3, 29), date(2026, 3, 29))
    assert end - start == timedelta(hours=23)
    assert start == datetime(2026, 3, 28, 23, tzinfo=UTC)


def test_amsterdam_range_is_inclusive_of_end_day() -> None:
    start, end = amsterdam_range(date(2026, 11, 1), date(2026, 11, 30))
    assert start == datetime(2026, 10, 31, 23, tzinfo=UTC)
    assert end == datetime(2026, 11, 30, 23, tzinfo=UTC)
