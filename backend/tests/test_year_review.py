"""The year review, from lines and receipts built in memory."""

from datetime import date

import pytest
from insight_lines import GROCERIES, line, receipt

from bonnetje.api import schemas
from bonnetje.insights.year import year_review

DRINKS = schemas.LineGroup(key="ah:2", kind="ah", name="Drinks", color=None, rest=False)


def test_totals_months_and_times() -> None:
    receipts = [
        receipt(date(2026, 1, 5), 3000, discount=-200, stamps=50, hour=9),
        receipt(date(2026, 1, 12), 1000, discount=-100, hour=9),
        receipt(date(2026, 3, 7), 2000, hour=17),
    ]
    review = year_review(2026, [], receipts, [], None)
    assert review.total_cents == 6000
    assert review.receipt_count == 3
    assert review.average_receipt_cents == 2000
    assert review.bonus_cents == 300
    assert review.stamps_cents == 50
    assert review.months[:4] == [4000, 0, 2000, 0]
    # 5 and 12 January 2026 are Mondays, 7 March a Saturday; 9:00 UTC is 10:00 in winter.
    assert review.weekdays == [2, 0, 0, 0, 0, 1, 0]
    assert review.hours[10] == 2
    assert review.hours[18] == 1
    assert review.previous is None
    assert review.deposit_returned_cents is None


def test_top_products_by_spend_and_by_times() -> None:
    lines = [
        line(date(2026, 2, 1), 1, 1000, receipt_id=1),
        line(date(2026, 2, 2), 2, 150, receipt_id=2),
        line(date(2026, 2, 3), 2, 150, receipt_id=3),
        line(date(2026, 2, 4), 2, 150, receipt_id=4),
        line(date(2026, 2, 4), None, 75, receipt_id=4, title=""),
    ]
    review = year_review(2026, lines, [], [], None)
    assert [p.webshop_id for p in review.top_by_spend] == [1, 2, None]
    assert [(p.webshop_id, p.times_bought) for p in review.top_by_count][:2] == [(2, 3), (1, 1)]
    unknown = review.top_by_spend[2]
    assert unknown.title == "LINE None"


def test_top_categories() -> None:
    lines = [
        line(date(2026, 2, 1), 1, 1000, group=GROCERIES),
        line(date(2026, 2, 1), 2, 300, group=DRINKS, deposit=15),
        line(date(2026, 5, 1), 2, 300, group=DRINKS, deposit=15),
    ]
    review = year_review(2026, lines, [], [], 10)
    assert [(c.group.key, c.cents) for c in review.categories] == [("ah:1", 1000), ("ah:2", 600)]
    assert review.deposit_paid_cents == 30
    assert review.deposit_returned_cents == 10


def test_price_rises_compare_the_first_and_last_day() -> None:
    lines = [
        line(date(2026, 1, 10), 1, 200),
        line(date(2026, 3, 10), 1, 210),
        line(date(2026, 6, 10), 1, 250),
        # Bought often but too close together.
        line(date(2026, 6, 1), 2, 100),
        line(date(2026, 6, 15), 2, 150),
        line(date(2026, 6, 29), 2, 200),
        # Got cheaper.
        line(date(2026, 1, 10), 3, 300),
        line(date(2026, 4, 10), 3, 300),
        line(date(2026, 8, 10), 3, 280),
    ]
    review = year_review(2026, lines, [], [], None)
    assert len(review.price_rises) == 1
    rise = review.price_rises[0]
    assert (rise.webshop_id, rise.before_cents, rise.now_cents) == (1, 200, 250)
    assert rise.change == pytest.approx(0.25)
    assert (rise.first_bought, rise.last_bought) == (date(2026, 1, 10), date(2026, 6, 10))


def test_previous_year() -> None:
    previous = [receipt(date(2025, 6, 1), 5000, discount=-500)]
    review = year_review(2026, [], [receipt(date(2026, 6, 1), 6000)], previous, None)
    assert review.previous == schemas.YearTotals(
        total_cents=5000, receipt_count=1, average_receipt_cents=5000, bonus_cents=500
    )
