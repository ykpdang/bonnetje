"""The anomaly checks, on handmade inputs and through GET /api/anomalies."""

import secrets
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, date, datetime, timedelta
from itertools import count
from typing import Literal
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import ClientFactory

from bonnetje.analytics.anomalies import (
    AnalyticsInput,
    Scored,
    detect_lapses,
    detect_new_regulars,
    detect_price_rises,
    detect_spending,
    history_start,
    run_detectors,
)
from bonnetje.api import schemas
from bonnetje.periods import Period, period_for, previous_periods

USER = uuid4()
KAAS = schemas.LineGroup(key="ah:1", kind="ah", name="Kaas", color=None, rest=False)
BROOD = schemas.LineGroup(key="ah:2", kind="ah", name="Brood", color=None, rest=False)
VLEES = schemas.LineGroup(key="ah:3", kind="ah", name="Vlees", color=None, rest=False)
HUISHOUDEN = schemas.LineGroup(key="ah:4", kind="ah", name="Huishouden", color=None, rest=False)
SNOEP = schemas.LineGroup(key="ah:5", kind="ah", name="Snoep", color=None, rest=False)
UNKNOWN = schemas.LineGroup(key="unknown", kind="unknown", name="Unknown", color=None, rest=False)
KWARK = [schemas.CategoryNode(id=50, name="Zuivel"), schemas.CategoryNode(id=501, name="Kwark")]
EIEREN = [schemas.CategoryNode(id=50, name="Zuivel"), schemas.CategoryNode(id=502, name="Eieren")]
_ids = count(1)


def _at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def _line(
    day: date,
    net: int,
    *,
    group: schemas.LineGroup = KAAS,
    webshop_id: int | None = None,
    title: str | None = None,
    unit_price: int | None = None,
    quantity: float = 1.0,
    weight: float | None = None,
    unit: str | None = None,
    flag: Literal["B", "BB"] | None = None,
    discount: int = 0,
    size: str | None = None,
    category: list[schemas.CategoryNode] | None = None,
) -> schemas.Line:
    return schemas.Line(
        id=next(_ids),
        receipt_id=next(_ids),
        user_id=USER,
        purchased_at=_at(day),
        hq_id=1,
        webshop_id=webshop_id,
        name="AH ARTIKEL",
        title=title,
        image_url=None,
        quantity=quantity,
        weight_amount=weight,
        weight_unit=unit,
        unit_price_cents=unit_price,
        amount_cents=net,
        sales_unit_size=size,
        discount_share_cents=discount,
        net_cents=net + discount,
        deposit_cents=0,
        discount_flag=flag,
        category_path=category or [],
        group=group,
        drill_path=[],
    )


def _buy(
    day: date,
    webshop_id: int,
    price: int,
    *,
    quantity: int = 1,
    size: str | None = None,
    title: str | None = None,
    flag: Literal["B", "BB"] | None = None,
    discount: int = 0,
    category: list[schemas.CategoryNode] | None = None,
) -> schemas.Line:
    """A purchase of quantity packs at a shelf price of price each."""
    return _line(
        day,
        price * quantity,
        webshop_id=webshop_id,
        title=title or f"Product {webshop_id}",
        unit_price=price if quantity > 1 else None,
        quantity=quantity,
        size=size,
        flag=flag,
        discount=discount,
        category=category,
    )


def _receipt(day: date, total: int) -> schemas.Receipt:
    return schemas.Receipt(
        id=next(_ids),
        user_id=USER,
        purchased_at=_at(day),
        store="AH",
        total_cents=total,
        discount_total_cents=0,
        stamps_cents=0,
        line_count=5,
    )


def _findings(scored: Sequence[Scored]) -> list[schemas.Finding]:
    return [finding for _, finding in scored]


def _mid(p: Period) -> date:
    return p.start + timedelta(days=3)


def _monthly(history: list[Period], cents: int, group: schemas.LineGroup) -> list[schemas.Line]:
    return [_line(_mid(p), cents, group=group) for p in history]


NOVEMBER = period_for("month", date(2026, 11, 1))
MONTHS = previous_periods(NOVEMBER, 12)  # Oct 2026 back to Nov 2025
# Newest first; the median is 50000 and the scaled MAD is below the 5% floor of 2500.
MONTH_TOTALS = [48000, 50000, 52000, 49000, 51000, 47000, 53000, 50000, 49500, 50500, 48500, 51500]


def _month_receipts(totals: list[int] = MONTH_TOTALS) -> list[schemas.Receipt]:
    return [_receipt(_mid(p), total) for p, total in zip(MONTHS, totals, strict=True)]


def _spending(
    period: Period,
    lines: list[schemas.Line],
    receipts: list[schemas.Receipt],
    first: date,
    today: date = date(2026, 12, 31),
) -> list[schemas.Finding]:
    return _findings(detect_spending(AnalyticsInput(period, lines, receipts, first, today=today)))


# R1, spent more than usual


def test_spend_up_names_its_drivers() -> None:
    lines = [
        *_monthly(MONTHS, 10000, KAAS),
        *_monthly(MONTHS, 5000, BROOD),
        *_monthly(MONTHS, 3000, VLEES),
        _line(date(2026, 11, 10), 22000, group=KAAS),
        _line(date(2026, 11, 10), 9000, group=BROOD),
        _line(date(2026, 11, 10), 4000, group=VLEES),
    ]
    receipts = [*_month_receipts(), _receipt(date(2026, 11, 10), 70000)]

    findings = _spending(NOVEMBER, lines, receipts, date(2025, 10, 1))

    assert findings == [
        schemas.SpendUp(
            total_cents=70000,
            usual_cents=50000,
            drivers=[
                schemas.SpendDriver(group=KAAS, extra_cents=12000),
                schemas.SpendDriver(group=BROOD, extra_cents=4000),
            ],
            last_year_cents=None,
        )
    ]


def test_spend_up_spread_over_many_groups() -> None:
    groups = [
        schemas.LineGroup(key=f"ah:{100 + i}", kind="ah", name=f"G{i}", color=None, rest=False)
        for i in range(8)
    ]
    lines = [line for g in groups for line in _monthly(MONTHS, 5000, g)]
    lines += [_line(date(2026, 11, 10), 7500, group=g) for g in groups]
    receipts = [*_month_receipts(), _receipt(date(2026, 11, 10), 70000)]

    finding, *spikes = _spending(NOVEMBER, lines, receipts, date(2025, 10, 1))

    assert isinstance(finding, schemas.SpendUp)
    assert finding.drivers == []
    assert {f.kind for f in spikes} == {"category_spike"}


def test_spend_up_notes_the_same_month_last_year() -> None:
    totals = [*MONTH_TOTALS[:-1], 65000]  # November 2025
    receipts = [*_month_receipts(totals), _receipt(date(2026, 11, 10), 70000)]

    [finding] = _spending(NOVEMBER, [], receipts, date(2025, 10, 1))

    assert isinstance(finding, schemas.SpendUp)
    assert finding.last_year_cents == 65000


def test_spend_up_needs_history() -> None:
    """Months that start before the first purchase do not count; four are needed."""
    receipts = [*_month_receipts(), _receipt(date(2026, 11, 10), 90000)]

    assert _spending(NOVEMBER, [], receipts, date(2026, 7, 15)) == []
    assert _spending(NOVEMBER, [], receipts, date(2026, 7, 1)) != []


WEEK = period_for("week", date(2026, 11, 16))
WEEKS = previous_periods(WEEK, 12)
# Weekly totals swing a lot: median 12500, scaled MAD 4448.
WEEK_TOTALS = [6000, 19000, 9000, 16000, 7000, 18000, 12000, 15000, 10000, 13000, 11000, 14000]


@pytest.mark.parametrize(("extra", "flagged"), [(0, False), (10000, True)])
def test_big_sunday_trip_in_a_normal_week(extra: int, flagged: bool) -> None:
    receipts = [_receipt(_mid(p), total) for p, total in zip(WEEKS, WEEK_TOTALS, strict=True)]
    receipts += [
        _receipt(date(2026, 11, 17), 3000),
        _receipt(date(2026, 11, 19), 5000 + extra),
        _receipt(date(2026, 11, 22), 12000),  # a big Sunday shop
    ]

    findings = _spending(WEEK, [], receipts, date(2026, 1, 1))

    assert [f.kind for f in findings] == (["spend_up"] if flagged else [])


def test_december_like_last_december() -> None:
    december = period_for("month", date(2025, 12, 1))
    history = previous_periods(december, 12)
    receipts = [_receipt(_mid(p), 54000) for p in history]
    receipts.append(_receipt(date(2025, 12, 10), 52600))
    lines = [
        _line(date(2024, 12, 10), 3000, group=SNOEP),  # chocolate last December
        _line(date(2025, 12, 10), 3200, group=SNOEP),
    ]

    assert _spending(december, lines, receipts, date(2024, 8, 10)) == []
    without_last_year = _spending(december, lines[1:], receipts, date(2024, 8, 10))
    assert [f.kind for f in without_last_year] == ["category_spike"]


def test_month_in_progress_is_checked_against_a_full_month() -> None:
    today = date(2026, 11, 10)
    so_far = [*_month_receipts(), _receipt(date(2026, 11, 3), 30000)]
    assert _spending(NOVEMBER, [], so_far, date(2025, 10, 1), today=today) == []

    already_high = [*so_far, _receipt(date(2026, 11, 9), 40000)]
    [finding] = _spending(NOVEMBER, [], already_high, date(2025, 10, 1), today=today)
    assert isinstance(finding, schemas.SpendUp)
    assert (finding.total_cents, finding.usual_cents) == (70000, 50000)


def test_year_needs_two_full_years() -> None:
    year = period_for("year", date(2026, 6, 1))
    receipts = [_receipt(date(y, 6, 1), 600000) for y in (2024, 2025)]
    receipts.append(_receipt(date(2026, 6, 1), 900000))

    assert _spending(year, [], receipts, date(2024, 8, 10)) == []
    [finding] = _spending(year, [], receipts, date(2024, 1, 1))
    assert isinstance(finding, schemas.SpendUp)


# R2, category spike


def _flat_month_receipts() -> list[schemas.Receipt]:
    return [*_month_receipts([50000] * 12), _receipt(date(2026, 11, 10), 50000)]


def test_spike_names_its_top_product() -> None:
    lines = [
        *_monthly(MONTHS, 800, HUISHOUDEN),
        _line(date(2026, 11, 5), 2198, group=HUISHOUDEN, webshop_id=77, title="Ontstopper"),
        _line(date(2026, 11, 5), 1500, group=HUISHOUDEN, webshop_id=78, title="Afwasmiddel"),
        _line(date(2026, 11, 20), 1537, group=HUISHOUDEN, webshop_id=79, title="Sponzen"),
    ]

    findings = _spending(NOVEMBER, lines, _flat_month_receipts(), date(2025, 10, 1))

    assert findings == [
        schemas.CategorySpike(
            group=HUISHOUDEN,
            current_cents=5235,
            usual_cents=800,
            top_product=schemas.TopProduct(webshop_id=77, title="Ontstopper", cents=2198),
        )
    ]


def test_spike_without_a_top_product() -> None:
    lines = [*_monthly(MONTHS, 800, HUISHOUDEN)]
    lines += [_line(date(2026, 11, d), 1100, group=HUISHOUDEN, webshop_id=d) for d in range(1, 5)]

    [spike] = _spending(NOVEMBER, lines, _flat_month_receipts(), date(2025, 10, 1))

    assert isinstance(spike, schemas.CategorySpike)
    assert spike.top_product is None
    assert spike.tag is None


@pytest.mark.parametrize(("tags", "tag"), [(["party", "zaterdag"], "party"), ([], None)])
def test_spike_names_the_tag_of_the_receipt_behind_it(tags: list[str], tag: str | None) -> None:
    party = _receipt(date(2026, 11, 7), 50000).model_copy(update={"tags": tags})
    lines = [*_monthly(MONTHS, 800, HUISHOUDEN)]
    lines += [
        _line(date(2026, 11, 7), 1100, group=HUISHOUDEN, webshop_id=d).model_copy(
            update={"receipt_id": party.id}
        )
        for d in range(1, 5)
    ]

    [spike] = _spending(NOVEMBER, lines, [*_month_receipts([50000] * 12), party], date(2025, 10, 1))

    assert isinstance(spike, schemas.CategorySpike)
    assert spike.tag == tag


def test_small_category_ignored() -> None:
    lines = [*_monthly(MONTHS, 100, KAAS), _line(date(2026, 11, 10), 1500)]

    assert _spending(NOVEMBER, lines, _flat_month_receipts(), date(2025, 10, 1)) == []


def test_spike_skips_unknown() -> None:
    lines = [*_monthly(MONTHS, 2200, UNKNOWN), _line(date(2026, 11, 10), 9000, group=UNKNOWN)]

    assert _spending(NOVEMBER, lines, _flat_month_receipts(), date(2025, 10, 1)) == []


def test_spike_needs_history() -> None:
    lines = [*_monthly(MONTHS[:3], 800, KAAS), _line(date(2026, 11, 10), 9000)]

    assert _spending(NOVEMBER, lines, _flat_month_receipts(), date(2026, 8, 1)) == []


def test_no_category_spikes_in_a_week() -> None:
    receipts = [_receipt(_mid(p), 12000) for p in WEEKS]
    receipts.append(_receipt(date(2026, 11, 18), 12000))
    lines = [_line(_mid(p), 300, group=SNOEP) for p in WEEKS]
    lines.append(_line(date(2026, 11, 18), 6000, group=SNOEP))

    assert _spending(WEEK, lines, receipts, date(2026, 1, 1)) == []


# R3, price rise

BROCCOLI = 42


def _broccoli_year(price: int = 107, quantity: int = 2) -> list[schemas.Line]:
    """A 400 g pack bought monthly from November 2025 to October 2026."""
    days = [date(2025, 11, 10)] + [date(2026, m, 10) for m in range(1, 11)] + [date(2025, 12, 10)]
    return [
        _buy(day, BROCCOLI, price, quantity=quantity, size="400 g", title="Broccoli")
        for day in sorted(days)
    ]


def _rises(period: Period, lines: list[schemas.Line], first: date) -> list[schemas.Finding]:
    lines = sorted(lines, key=lambda line: (line.purchased_at, line.id))
    inp = AnalyticsInput(period, lines, [], first, today=date(2026, 12, 31))
    return _findings(detect_price_rises(inp))


def test_price_rise_per_kg() -> None:
    lines = [
        *_broccoli_year(),
        _buy(date(2026, 11, 12), BROCCOLI, 151, size="400 g", title="Broccoli"),
    ]

    findings = _rises(NOVEMBER, lines, date(2025, 11, 10))

    assert findings == [
        schemas.PriceRise(
            webshop_id=BROCCOLI,
            title="Broccoli",
            unit="kg",
            before_cents=268,
            now_cents=378,
            months_high=12,
            yearly_extra_cents=1056,  # 1.10 per kg on 12 x 2 x 0.4 kg
            before_size=None,
            now_size=None,
            now_pack_cents=None,
        )
    ]


def test_bonus_line_counts_at_its_shelf_price() -> None:
    lines = [
        _buy(date(2026, 8, 5), 9, 195, quantity=3),
        _buy(date(2026, 9, 5), 9, 195, quantity=3, flag="B", discount=-150),
        _buy(date(2026, 10, 5), 9, 195, quantity=3),
        _buy(date(2026, 11, 5), 9, 260, flag="B", discount=-100),
    ]

    [rise] = _rises(NOVEMBER, lines, date(2026, 8, 5))

    assert isinstance(rise, schemas.PriceRise)
    assert (rise.unit, rise.before_cents, rise.now_cents) == ("item", 195, 260)
    assert rise.yearly_extra_cents == 585


def test_produce_back_at_a_known_price() -> None:
    prices = [
        (date(2025, 12, 5), 95),
        (date(2026, 3, 5), 65),
        (date(2026, 6, 5), 65),
        (date(2026, 8, 5), 65),
        (date(2026, 10, 5), 65),
    ]
    lines = [_buy(day, 5, price, quantity=10) for day, price in prices]
    lines.append(_buy(date(2026, 11, 5), 5, 95))

    assert _rises(NOVEMBER, lines, date(2025, 12, 5)) == []


def test_seasonal_price_last_year() -> None:
    lines = [_buy(date(2026, m, 5), 5, 100, quantity=10) for m in range(1, 11)]
    lines.append(_buy(date(2026, 11, 25), 5, 140))
    assert [f.kind for f in _rises(NOVEMBER, lines, date(2025, 1, 1))] == ["price_rise"]

    last_autumn = _buy(date(2025, 10, 28), 5, 140)
    assert _rises(NOVEMBER, [last_autumn, *lines], date(2025, 1, 1)) == []


def test_rarely_bought_product_ignored() -> None:
    lines = [_buy(date(2026, m, 5), 9, 195) for m in (8, 9, 10)]
    lines.append(_buy(date(2026, 11, 5), 9, 260))

    assert _rises(NOVEMBER, lines, date(2026, 8, 5)) == []


def test_price_rise_needs_recent_points_on_three_days() -> None:
    two_days = [_buy(date(2026, 9, 5), 9, 195, quantity=5), _buy(date(2026, 10, 5), 9, 195)]
    two_days.append(_buy(date(2026, 10, 5), 9, 195, quantity=5))
    old = [_buy(date(2026, m, 5), 9, 195, quantity=5) for m in (2, 3, 4, 5, 6)]
    now = _buy(date(2026, 11, 5), 9, 295)

    assert _rises(NOVEMBER, [*two_days, now], date(2026, 1, 1)) == []
    assert _rises(NOVEMBER, [*old, now], date(2026, 1, 1)) == []


def test_smaller_pack_shows_both_sizes() -> None:
    lines = [_buy(date(2026, m, 5), 3, 249, quantity=2, size="225 g") for m in range(1, 11)]
    lines.append(_buy(date(2026, 11, 5), 3, 249, size="200 g"))

    [rise] = _rises(NOVEMBER, lines, date(2026, 1, 5))

    assert isinstance(rise, schemas.PriceRise)
    assert (rise.unit, rise.before_cents, rise.now_cents) == ("kg", 1107, 1245)
    assert (rise.before_size, rise.now_size, rise.now_pack_cents) == ("225 g", "200 g", 249)


def test_product_bought_before_the_year_is_highest_in_a_year() -> None:
    """The earliest purchase in the year is 11 calendar months back; older ones exist."""
    days = [date(2025, m, 20) for m in (8, 9, 10, 11, 12)] + [
        date(2026, m, 20) for m in range(1, 11)
    ]
    lines = [_buy(day, 8, 100, quantity=10) for day in days]
    lines.append(_buy(date(2026, 11, 5), 8, 150))

    [rise] = _rises(NOVEMBER, lines, date(2025, 8, 20))

    assert isinstance(rise, schemas.PriceRise)
    assert rise.months_high == 12


def test_same_size_in_other_words_is_no_pack_change() -> None:
    lines = [_buy(date(2026, m, 5), 3, 249, quantity=2, size="500 g") for m in range(1, 11)]
    lines.append(_buy(date(2026, 11, 5), 3, 299, size="500 gram"))

    [rise] = _rises(NOVEMBER, lines, date(2026, 1, 5))

    assert isinstance(rise, schemas.PriceRise)
    assert (rise.before_size, rise.now_size, rise.now_pack_cents) == (None, None, None)


def test_weighed_product_shows_no_pack_sizes() -> None:
    def weighed(day: date, amount: int, size: str) -> schemas.Line:
        return _line(day, amount, webshop_id=7, title="Kaas", weight=0.5, unit="KG", size=size)

    lines = [weighed(date(2026, m, 5), 600, "ca. 755 g") for m in range(1, 11)]
    lines.append(weighed(date(2026, 11, 5), 700, "ca. 750 g"))

    [rise] = _rises(NOVEMBER, lines, date(2026, 1, 5))

    assert isinstance(rise, schemas.PriceRise)
    assert (rise.before_size, rise.now_size) == (None, None)


def test_only_prices_on_the_same_basis_are_compared() -> None:
    lines = [_buy(date(2026, m, 5), 4, 100, quantity=10) for m in range(1, 11)]
    lines.append(_buy(date(2026, 11, 5), 4, 199, size="500 g"))

    assert _rises(NOVEMBER, lines, date(2026, 1, 5)) == []


def test_weighed_lines_compare_their_price_per_kg() -> None:
    def weighed(day: date, amount: int, kilograms: float) -> schemas.Line:
        return _line(day, amount, webshop_id=7, title="Kipfilet", weight=kilograms, unit="KG")

    lines = [weighed(date(2026, m, 5), 600, 0.5) for m in range(1, 11)]
    lines.append(weighed(date(2026, 11, 5), 560, 0.4))

    [rise] = _rises(NOVEMBER, lines, date(2026, 1, 5))

    assert isinstance(rise, schemas.PriceRise)
    assert (rise.unit, rise.before_cents, rise.now_cents) == ("kg", 1200, 1400)
    assert rise.yearly_extra_cents == 1000  # 2.00 per kg on 5 kg
    assert rise.months_high == 10


def test_price_rise_flagged_once() -> None:
    lines = [_buy(date(2026, m, 10), 6, 195, quantity=4) for m in range(1, 11)]
    lines += [_buy(date(2026, 11, d), 6, 215, quantity=4) for d in (5, 20)]
    lines.append(_buy(date(2026, 12, 5), 6, 215))

    assert [f.kind for f in _rises(NOVEMBER, lines, date(2026, 1, 10))] == ["price_rise"]
    december = period_for("month", date(2026, 12, 1))
    assert _rises(december, lines, date(2026, 1, 10)) == []


def test_lines_without_a_product_ignored() -> None:
    lines = [_line(date(2026, m, 5), 195, quantity=1) for m in range(1, 11)]
    lines.append(_line(date(2026, 11, 5), 295))

    assert _rises(NOVEMBER, lines, date(2026, 1, 5)) == []


# R4 and R5, switched product and staple not bought lately


def _weekly(
    last: date,
    weeks: int,
    webshop_id: int,
    price: int,
    title: str,
    *,
    size: str | None = None,
    category: list[schemas.CategoryNode] | None = None,
) -> list[schemas.Line]:
    """A product bought every week, ending on last."""
    days = [last - timedelta(weeks=n) for n in reversed(range(weeks))]
    return [_buy(day, webshop_id, price, title=title, size=size, category=category) for day in days]


def _lapses(period: Period, lines: list[schemas.Line], first: date) -> list[schemas.Finding]:
    lines = sorted(lines, key=lambda line: (line.purchased_at, line.id))
    inp = AnalyticsInput(period, lines, [], first, today=date(2027, 6, 1))
    return _findings(detect_lapses(inp))


def test_staple_lapsed_once_in_the_period_it_became_overdue() -> None:
    lines = _weekly(date(2026, 7, 26), 30, 11, 329, "Eieren", category=EIEREN)
    lapsed = schemas.StapleLapsed(
        webshop_id=11, title="Eieren", usual_days=7, last_bought=date(2026, 7, 26)
    )
    first = date(2026, 1, 4)

    # Overdue after max(3 x 7, 42) days: Sunday 6 September.
    due_week = period_for("week", date(2026, 9, 6))
    assert _lapses(due_week, lines, first) == [lapsed]
    assert _lapses(period_for("month", date(2026, 9, 1)), lines, first) == [lapsed]
    for day in (date(2026, 8, 30), date(2026, 9, 7)):
        assert _lapses(period_for("week", day), lines, first) == []
    for month in (8, 10):
        assert _lapses(period_for("month", date(2026, month, 1)), lines, first) == []


def test_due_day_counts_whole_days_of_the_limit() -> None:
    last = date(2026, 6, 30)
    days = [last]
    for gap in [14, 15] * 6:  # median 14.5, so the limit is 43.5 days
        days.insert(0, days[0] - timedelta(days=gap))
    lines = [_buy(day, 15, 249, title="Volkoren brood") for day in days]
    lines.append(_buy(last + timedelta(days=44), 15, 249, title="Volkoren brood"))

    findings = _lapses(period_for("week", last + timedelta(days=43)), lines, days[0])

    assert findings == [
        schemas.StapleLapsed(webshop_id=15, title="Volkoren brood", usual_days=15, last_bought=last)
    ]


def test_staple_not_overdue_before_today() -> None:
    lines = _weekly(date(2026, 7, 26), 30, 11, 329, "Eieren")
    september = period_for("month", date(2026, 9, 1))
    inp = AnalyticsInput(september, lines, [], date(2026, 1, 4), today=date(2026, 9, 3))

    assert detect_lapses(inp) == []


def test_occasional_product_is_no_staple_or_regular() -> None:
    days = [
        date(2025, 3, 10),
        date(2025, 11, 20),
        date(2025, 11, 28),
        date(2025, 12, 5),
        date(2025, 12, 15),
        date(2026, 6, 1),
    ]
    lines = [_buy(day, 12, 349, title="Chocolade framboos") for day in days]
    first = date(2024, 8, 10)

    for month in range(11, 21):
        period = period_for("month", date(2025 + (month - 1) // 12, (month - 1) % 12 + 1, 1))
        inp = AnalyticsInput(period, lines, [], first, today=date(2027, 1, 1))
        assert run_detectors(inp) == []


def test_product_that_comes_and_goes_is_no_staple() -> None:
    """A gap as long as the limit in the window shows the product is not steady."""
    lines = [
        *_weekly(date(2026, 3, 29), 12, 14, 189, "Bolletjes"),
        *_weekly(date(2026, 7, 26), 12, 14, 189, "Bolletjes"),  # after a 7-week break
    ]

    assert _lapses(period_for("month", date(2026, 9, 1)), lines, date(2026, 1, 1)) == []
    steady = _weekly(date(2026, 7, 26), 30, 14, 189, "Bolletjes")
    assert _lapses(period_for("month", date(2026, 9, 1)), steady, date(2026, 1, 1)) != []


def test_seasonal_fruit_paused_last_year() -> None:
    this_summer = _weekly(date(2026, 8, 24), 13, 13, 399, "Kersen")
    october = period_for("month", date(2026, 10, 1))

    last_summer = _weekly(date(2025, 8, 25), 13, 13, 399, "Kersen")
    assert _lapses(october, [*last_summer, *this_summer], date(2025, 1, 1)) == []

    into_autumn = _weekly(date(2025, 10, 20), 21, 13, 399, "Kersen")
    findings = _lapses(october, [*into_autumn, *this_summer], date(2025, 1, 1))
    assert [f.kind for f in findings] == ["staple_lapsed"]


def test_three_variants_switching_to_one_product() -> None:
    lines: list[schemas.Line] = []
    for webshop_id, title, last in (
        (21, "Skyr perzik", date(2025, 11, 2)),
        (22, "Skyr aardbei", date(2025, 11, 9)),
        (23, "Skyr vanille", date(2025, 11, 16)),
    ):
        lines += _weekly(last, 22, webshop_id, 608, title, size="450 g", category=KWARK)
    lines += _weekly(
        date(2026, 1, 28), 13, 24, 487, "Skyr naturel groot", size="1 kg", category=KWARK
    )
    first = date(2025, 1, 1)

    december = _lapses(period_for("month", date(2025, 12, 1)), lines, first)
    january = _lapses(period_for("month", date(2026, 1, 1)), lines, first)

    assert january == []
    [switch] = december
    assert isinstance(switch, schemas.Switched)
    assert (switch.from_title, switch.to_title) == ("Skyr perzik", "Skyr naturel groot")
    assert (switch.from_webshop_id, switch.to_webshop_id) == (21, 24)
    assert (switch.unit, switch.from_cents, switch.to_cents) == ("kg", 1351, 487)
    # 864 cents per kg less, on 22 x 0.45 kg per 180 days.
    assert switch.monthly_change_cents == round(-864 * 22 * 0.45 / 6)


def test_switch_that_costs_about_the_same_is_not_shown() -> None:
    lines = _weekly(date(2025, 11, 2), 22, 21, 608, "Skyr perzik", size="450 g", category=KWARK)
    lines += _weekly(
        date(2026, 1, 28), 13, 24, 1351, "Skyr naturel groot", size="1 kg", category=KWARK
    )

    assert _lapses(period_for("month", date(2025, 12, 1)), lines, date(2025, 1, 1)) == []


def test_switch_between_items_without_a_size_compares_per_item() -> None:
    lines = _weekly(date(2025, 11, 2), 22, 21, 95, "Komkommer", category=EIEREN)
    lines += _weekly(date(2026, 1, 28), 13, 24, 165, "Biologische komkommer", category=EIEREN)

    [switch] = _lapses(period_for("month", date(2025, 12, 1)), lines, date(2025, 1, 1))

    assert isinstance(switch, schemas.Switched)
    assert (switch.unit, switch.from_cents, switch.to_cents) == ("item", 95, 165)
    # 0.70 more per item, on 22 items per 180 days.
    assert switch.monthly_change_cents == round(70 * 22 / 6)


def test_loose_item_and_pack_are_not_compared() -> None:
    """Only one of the two has a price per kg, so the staple is reported as lapsed."""
    lines = _weekly(date(2025, 11, 2), 22, 21, 608, "Skyr perzik", size="450 g", category=KWARK)
    lines += _weekly(date(2026, 1, 28), 13, 24, 300, "Skyr naturel", category=KWARK)

    findings = _lapses(period_for("month", date(2025, 12, 1)), lines, date(2025, 1, 1))

    assert [f.kind for f in findings] == ["staple_lapsed"]
    reversed_sizes = _weekly(date(2025, 11, 2), 22, 21, 95, "Paprika", category=EIEREN)
    reversed_sizes += _weekly(
        date(2026, 1, 28), 13, 24, 299, "Groentemix", size="400 g", category=EIEREN
    )
    findings = _lapses(period_for("month", date(2025, 12, 1)), reversed_sizes, date(2025, 1, 1))
    assert [f.kind for f in findings] == ["staple_lapsed"]


def test_staple_is_reported_when_no_price_basis_is_shared() -> None:
    lines = _weekly(date(2025, 11, 2), 22, 21, 189, "Halfvolle melk", size="1 l", category=KWARK)
    lines += [
        _line(day, 450, webshop_id=24, title="Verse kaas", weight=0.3, unit="KG", category=KWARK)
        for day in (date(2025, 11, 10), date(2025, 11, 20), date(2025, 12, 1))
    ]

    findings = _lapses(period_for("month", date(2025, 12, 1)), lines, date(2025, 1, 1))

    assert [f.kind for f in findings] == ["staple_lapsed"]


# R6, new regular

GRANOLA_DAYS = [date(2026, 10, 1), date(2026, 10, 15), date(2026, 10, 29), date(2026, 11, 12)]


def _regulars(
    period: Period, lines: list[schemas.Line], first: date = date(2025, 1, 1)
) -> list[schemas.Finding]:
    lines = sorted(lines, key=lambda line: (line.purchased_at, line.id))
    inp = AnalyticsInput(period, lines, [], first, today=date(2026, 11, 30))
    return _findings(detect_new_regulars(inp))


def test_new_regular() -> None:
    lines = [_buy(day, 31, 320, title="Granola bar") for day in GRANOLA_DAYS]

    assert _regulars(NOVEMBER, lines) == [
        schemas.NewRegular(
            webshop_id=31, title="Granola bar", times=4, weeks_window=8, spent_cents=1280
        )
    ]
    assert _regulars(period_for("month", date(2026, 10, 1)), lines) == []


def test_new_regular_needs_400_days_of_data() -> None:
    lines = [_buy(day, 31, 320, title="Granola bar") for day in GRANOLA_DAYS]

    assert _regulars(NOVEMBER, lines, first=date(2026, 6, 1)) == []


def test_seasonal_return_is_no_new_regular() -> None:
    lines = [_buy(day, 31, 320, title="Granola bar") for day in GRANOLA_DAYS]
    lines.append(_buy(date(2025, 11, 10), 31, 320, title="Granola bar"))

    assert _regulars(NOVEMBER, lines) == []


def test_cheap_new_regular_ignored() -> None:
    lines = [_buy(day, 31, 150, title="Granola bar") for day in GRANOLA_DAYS]

    assert _regulars(NOVEMBER, lines) == []


def test_new_regular_counts_pack_variants_as_one_product() -> None:
    lines = [
        _buy(day, 31 + i % 2, 320, title="AH  Granola bar" if i % 2 else "AH Granola Bar")
        for i, day in enumerate(GRANOLA_DAYS)
    ]

    [regular] = _regulars(NOVEMBER, lines)

    assert isinstance(regular, schemas.NewRegular)
    assert (regular.webshop_id, regular.times) == (32, 4)


# Ranking and limit


def _rising_products(period_start: date, count: int) -> list[schemas.Line]:
    """Products 1..count whose price rises in the period; a higher id buys more."""
    lines: list[schemas.Line] = []
    for webshop_id in range(1, count + 1):
        for m in range(1, 11):
            lines.append(_buy(date(2026, m, 5), webshop_id, 100, quantity=webshop_id))
        lines.append(_buy(period_start + timedelta(days=1), webshop_id, 150))
    return lines


def test_cap_and_order_per_month() -> None:
    lines = sorted(_rising_products(NOVEMBER.start, 7), key=lambda line: line.purchased_at)
    receipts = [*_month_receipts(), _receipt(date(2026, 11, 10), 70000)]
    inp = AnalyticsInput(NOVEMBER, lines, receipts, date(2025, 10, 1), today=date(2026, 11, 30))

    findings = run_detectors(inp)

    assert len(findings) == 5
    assert findings[0].kind == "spend_up"
    assert [f.webshop_id for f in findings[1:] if isinstance(f, schemas.PriceRise)] == [7, 6, 5, 4]


def test_cap_and_order_per_week() -> None:
    lines = sorted(_rising_products(WEEK.start, 7), key=lambda line: line.purchased_at)
    inp = AnalyticsInput(WEEK, lines, [], date(2026, 1, 5), today=date(2026, 11, 22))

    findings = run_detectors(inp)

    assert [f.webshop_id for f in findings if isinstance(f, schemas.PriceRise)] == [7, 6, 5]


def test_year_shows_only_price_rises_and_spend() -> None:
    year = period_for("year", date(2026, 1, 1))
    lines = [_buy(date(2025, m, 5), 9, 100, quantity=10) for m in range(1, 13)]
    lines += _weekly(date(2026, 7, 26), 30, 11, 329, "Eieren")
    lines.append(_buy(date(2026, 3, 5), 9, 150))
    lines.sort(key=lambda line: (line.purchased_at, line.id))
    inp = AnalyticsInput(year, lines, [], date(2025, 1, 1), today=date(2026, 12, 31))

    assert [f.kind for f in run_detectors(inp)] == ["price_rise"]


def test_history_start_covers_every_rule() -> None:
    # A lapse due up to 90 days before the period is checked against the year before it,
    # plus or minus 30 days, so the switch repeat check sees the same switches in any view.
    assert history_start(NOVEMBER) == NOVEMBER.start - timedelta(days=90 + 365 + 30)
    assert history_start(WEEK) == WEEK.start - timedelta(days=90 + 365 + 30)
    assert history_start(period_for("year", date(2026, 6, 1))) == date(2021, 1, 1)


# GET /api/anomalies


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _seed_purchase(
    owner: asyncpg.Connection, user_id: UUID, hq_id: int, at: datetime, price: int
) -> None:
    receipt_id = await owner.fetchval(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents,"
        " discount_total_cents, store, stamps_cents) values ($1, $2, $3, $4, 0, 'AH', 0)"
        " returning id",
        user_id,
        f"r-{uuid4()}",
        at,
        price,
    )
    await owner.execute(
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
        " unit_price_cents, amount_cents, deposit_cents, discount_share_cents)"
        " values ($1, $2, 1, $3, 'AH MELK', 1, $4, $4, 0, 0)",
        receipt_id,
        user_id,
        hq_id,
        price,
    )


async def _seed_product(owner: asyncpg.Connection) -> tuple[int, int]:
    """Insert a product without a category. Return (hq_id, webshop_id)."""
    hq_id, webshop_id = (10**12 + secrets.randbelow(10**12) for _ in range(2))
    await owner.execute(
        "insert into product (webshop_id, hq_id, title, brand, sales_unit_size, image_url)"
        " values ($1, $2, 'AH Halfvolle melk', 'AH', '1 l', null)",
        webshop_id,
        hq_id,
    )
    await owner.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
        " values ($1, '1 l', '-infinity')",
        webshop_id,
    )
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $2, now())",
        hq_id,
        webshop_id,
    )
    return hq_id, webshop_id


def _rise(webshop_id: int) -> dict[str, object]:
    return {
        "kind": "price_rise",
        "webshop_id": webshop_id,
        "title": "AH Halfvolle melk",
        "unit": "l",
        "before_cents": 195,
        "now_cents": 395,
        "months_high": 2,
        "yearly_extra_cents": 600,
        "before_size": None,
        "now_size": None,
        "now_pack_cents": None,
    }


async def test_household_scope_uses_members(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer, member = await make_api_client("Viewer"), await make_api_client("Member")
    viewer_id = UUID((await viewer.get("/api/me")).json()["id"])
    member_id = UUID((await member.get("/api/me")).json()["id"])
    household_id = await owner.fetchval(
        "insert into household (name, created_by) values ('Thuis', $1) returning id", viewer_id
    )
    for user_id, role in ((viewer_id, "owner"), (member_id, "member")):
        await owner.execute(
            "insert into household_member (household_id, user_id, role) values ($1, $2, $3)",
            household_id,
            user_id,
            role,
        )
    hq_id, webshop_id = await _seed_product(owner)
    for day in (date(2025, 9, 1), date(2025, 9, 20), date(2025, 10, 10)):
        await _seed_purchase(owner, member_id, hq_id, _at(day), 195)
    await _seed_purchase(owner, viewer_id, hq_id, _at(date(2025, 11, 10)), 395)

    params = {"period": "month", "date": "2025-11-15"}
    household = await viewer.get(
        "/api/anomalies", params={**params, "scope": f"household:{household_id}"}
    )
    alone = await viewer.get("/api/anomalies", params={**params, "scope": "me"})

    assert household.json() == [_rise(webshop_id)]
    assert alone.json() == []


async def test_endpoint_finds_price_rise(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = UUID((await api_client.get("/api/me")).json()["id"])
    hq_id, webshop_id = await _seed_product(owner)
    for day, price in (
        (datetime(2025, 9, 1, 10, tzinfo=UTC), 195),
        (datetime(2025, 9, 20, 10, tzinfo=UTC), 195),
        (datetime(2025, 10, 10, 10, tzinfo=UTC), 195),
        (datetime(2025, 11, 10, 10, tzinfo=UTC), 395),
    ):
        await _seed_purchase(owner, user_id, hq_id, day, price)

    response = await api_client.get(
        "/api/anomalies", params={"scope": "me", "period": "month", "date": "2025-11-15"}
    )

    assert response.status_code == 200
    assert response.json() == [_rise(webshop_id)]


async def test_endpoint_compares_with_older_receipts(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    """Receipts long before the period count toward the usual week."""
    user_id = UUID((await api_client.get("/api/me")).json()["id"])
    hq_id, _ = await _seed_product(owner)
    week = period_for("week", date(2025, 11, 12))
    for p in previous_periods(week, 12):
        await _seed_purchase(owner, user_id, hq_id, _at(p.start + timedelta(days=2)), 10000)
    await _seed_purchase(owner, user_id, hq_id, _at(date(2025, 11, 12)), 30000)

    response = await api_client.get(
        "/api/anomalies", params={"scope": "me", "period": "week", "date": "2025-11-12"}
    )

    # The week's single purchase also costs more than the earlier ones.
    assert [f["kind"] for f in response.json()] == ["spend_up", "price_rise"]


async def test_empty_user_gets_no_findings(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/anomalies", params={"scope": "me", "period": "month", "date": "2026-11-21"}
    )
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    ("period", "day"),
    [
        ("day", "2026-11-21"),
        ("month", "2026-02-30"),
        ("month", "21-11-2026"),
        ("year", "0001-06-01"),
        ("week", "9999-12-31"),
    ],
)
async def test_bad_period_or_date_is_invalid_request(
    api_client: httpx.AsyncClient, period: str, day: str
) -> None:
    response = await api_client.get(
        "/api/anomalies", params={"scope": "me", "period": period, "date": day}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"
