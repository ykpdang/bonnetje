"""Personal inflation: a fixed basket of products bought now and a year ago, priced in both."""

from datetime import date, timedelta

import pytest
from insight_lines import line

from bonnetje.api import schemas
from bonnetje.insights.inflation import basket_change, windows

BASE_DAYS = [date(2025, 9, 10), date(2025, 10, 10), date(2025, 11, 10)]
NOW_DAYS = [date(2026, 9, 10), date(2026, 10, 10), date(2026, 11, 10)]

Lines = list[schemas.Line]


def _bought(
    webshop_id: int, days: list[date], price: int, *, quantity: float = 1, size: str = "1 stuk"
) -> Lines:
    return [line(day, webshop_id, price, quantity=quantity, size=size) for day in days]


def _basket(count: int, before: int, now: int) -> tuple[Lines, Lines]:
    base: Lines = []
    current: Lines = []
    for webshop_id in range(1, count + 1):
        base += _bought(webshop_id, BASE_DAYS, before)
        current += _bought(webshop_id, NOW_DAYS, now)
    return base, current


def test_windows_for_a_month_are_three_months_and_the_same_days_a_year_earlier() -> None:
    found = windows("month", date(2026, 11, 5), today=date(2026, 11, 22))
    assert found == (
        (date(2026, 8, 23), date(2026, 11, 22)),
        (date(2025, 8, 23), date(2025, 11, 22)),
    )


def test_windows_for_a_past_month_end_at_its_last_day() -> None:
    found = windows("month", date(2026, 2, 5), today=date(2026, 11, 22))
    assert found == ((date(2025, 12, 1), date(2026, 2, 28)), (date(2024, 12, 1), date(2025, 2, 28)))


def test_windows_for_a_past_year_are_its_last_three_months() -> None:
    found = windows("year", date(2025, 3, 1), today=date(2026, 11, 22))
    assert found == (
        (date(2025, 10, 1), date(2025, 12, 31)),
        (date(2024, 10, 1), date(2024, 12, 31)),
    )


def test_windows_for_the_current_year_end_today() -> None:
    found = windows("year", date(2026, 3, 1), today=date(2026, 11, 22))
    assert found == (
        (date(2026, 8, 23), date(2026, 11, 22)),
        (date(2025, 8, 23), date(2025, 11, 22)),
    )


def test_no_windows_for_a_period_that_has_not_started() -> None:
    assert windows("month", date(2026, 12, 5), today=date(2026, 11, 22)) is None


def test_every_price_ten_percent_up() -> None:
    base, current = _basket(12, 200, 220)
    result = basket_change(base, current)
    assert result is not None
    assert result.change == pytest.approx(0.10)
    assert result.products == 12
    assert result.coverage == pytest.approx(1.0)


def test_weights_are_the_spend_in_the_base_window() -> None:
    base, current = _basket(10, 100, 100)
    # Product 99 doubles in price and was half of the base window's spend.
    base += _bought(99, BASE_DAYS, 1000)
    current += _bought(99, NOW_DAYS, 2000)
    result = basket_change(base, current)
    assert result is not None
    assert result.change == pytest.approx(0.5)
    top = result.contributors[0]
    assert (top.webshop_id, top.before_cents, top.now_cents) == (99, 1000, 2000)
    assert top.weight == pytest.approx(0.5)
    assert top.contribution == pytest.approx(0.5)


def test_quantity_bought_does_not_change_the_index() -> None:
    base, current = _basket(12, 200, 220)
    # Buying five at a time now only changes how many, not the price per item.
    current += _bought(1, [date(2026, 11, 12)], 1100, quantity=5)
    result = basket_change(base, current)
    assert result is not None
    assert result.change == pytest.approx(0.10)


def test_bonus_does_not_lower_the_shelf_price() -> None:
    base, current = _basket(12, 200, 200)
    current = [line(item.purchased_at.date(), item.webshop_id, 200, net=100) for item in current]
    result = basket_change(base, current)
    assert result is not None
    assert result.change == pytest.approx(0.0)


def test_a_product_bought_once_in_each_window_counts() -> None:
    base, current = _basket(12, 200, 220)
    base += _bought(50, BASE_DAYS[:1], 300)
    current += _bought(50, NOW_DAYS[-1:], 330)
    result = basket_change(base, current)
    assert result is not None
    assert result.products == 13
    assert result.change == pytest.approx(0.10)


def test_a_product_bought_in_one_window_only_is_left_out() -> None:
    base, current = _basket(12, 200, 220)
    base += _bought(50, BASE_DAYS, 300)
    current += _bought(51, NOW_DAYS, 900)
    result = basket_change(base, current)
    assert result is not None
    assert result.products == 12
    assert result.change == pytest.approx(0.10)


def test_varied_shopping_with_few_weekly_staples_has_a_result() -> None:
    # Ten weekly staples are only a sixth of the base window's spend; the rest is twenty
    # products bought once in each window and many one-offs, as in real households.
    weeks = range(13)
    base_weekly = [date(2025, 8, 25) + timedelta(weeks=n) for n in weeks]
    now_weekly = [date(2026, 8, 24) + timedelta(weeks=n) for n in weeks]
    base: Lines = []
    current: Lines = []
    for webshop_id in range(1, 11):
        base += _bought(webshop_id, base_weekly, 100)
        current += _bought(webshop_id, now_weekly, 110)
    for webshop_id in range(100, 120):
        base += _bought(webshop_id, BASE_DAYS[1:2], 500)
        current += _bought(webshop_id, NOW_DAYS[1:2], 500)
    base += [line(date(2025, 10, 1), 500 + n, 1500) for n in range(40)]
    current += [line(date(2026, 10, 1), 600 + n, 1500) for n in range(40)]

    result = basket_change(base, current)
    assert result is not None
    assert result.products == 30
    assert result.coverage == pytest.approx(23_000 / 83_000)
    # The staples are 13,000 of the basket's 23,000 and went up 10%.
    assert result.change == pytest.approx(1_300 / 23_000)


def test_a_new_pack_size_is_compared_per_kg() -> None:
    base, current = _basket(11, 200, 200)
    base += _bought(60, BASE_DAYS, 300, size="500 g")
    # Same pack price, smaller pack: 50% more per kg.
    current += _bought(60, NOW_DAYS, 300, size="400 g")
    result = basket_change(base, current)
    assert result is not None
    pack = next(item for item in result.contributors if item.webshop_id == 60)
    assert (pack.unit, pack.before_cents, pack.now_cents) == ("kg", 600, 750)


def test_a_new_piece_count_is_not_compared() -> None:
    base, current = _basket(12, 200, 200)
    base += _bought(70, BASE_DAYS, 300, size="6 stuks")
    current += _bought(70, NOW_DAYS, 300, size="4 stuks")
    result = basket_change(base, current)
    assert result is not None
    assert result.products == 12


def test_too_few_products_shows_nothing() -> None:
    base, current = _basket(9, 200, 220)
    assert basket_change(base, current) is None


def test_too_little_of_the_spending_covered_shows_nothing() -> None:
    base, current = _basket(12, 100, 110)
    # One-off purchases make up most of the base window.
    base += [line(date(2025, 10, 1), 500 + n, 1000) for n in range(20)]
    assert basket_change(base, current) is None


def test_median_price_resists_one_odd_purchase() -> None:
    base, current = _basket(12, 200, 200)
    current += _bought(1, [date(2026, 11, 15)], 900)
    result = basket_change(base, current)
    assert result is not None
    assert result.change == pytest.approx(0.0)
