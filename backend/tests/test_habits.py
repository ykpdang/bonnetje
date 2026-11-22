"""Shopping habits, worked out on receipts and lines built in memory."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from bonnetje.api import schemas
from bonnetje.insights.habits import (
    build_trips,
    build_window,
    habits,
    storage_needed,
    thresholds,
)

USER = UUID("00000000-0000-0000-0000-0000000000aa")
OTHER = UUID("00000000-0000-0000-0000-0000000000bb")
# A Sunday.
END = date(2026, 11, 22)
LONG_AGO = date(2024, 1, 1)

Path = list[tuple[int, str]]
MILK: Path = [(10, "Zuivel, eieren"), (11, "Melk"), (12, "Halfvolle melk")]
SKYR: Path = [(10, "Zuivel, eieren"), (13, "Skyr met smaak")]
CHEESE: Path = [(10, "Zuivel, eieren"), (14, "Kaas")]
BREAD: Path = [(20, "Bakkerij"), (21, "Volkoren brood")]
LETTUCE: Path = [(30, "Groente, aardappelen"), (31, "Sla")]
PASTA: Path = [(40, "Pasta, rijst"), (41, "Spaghetti")]
CHIPS: Path = [(50, "Borrel, chips, snacks"), (51, "Chips")]
CHICKEN: Path = [(60, "Vlees"), (61, "Kipfilet")]


@dataclass
class Shop:
    """Receipts and lines of a made-up scope."""

    receipts: list[schemas.Receipt] = field(default_factory=list)
    lines: list[schemas.Line] = field(default_factory=list)

    def trip(
        self,
        day: date,
        total: int,
        items: list[tuple[int | None, Path]] | None = None,
        *,
        hour: int = 11,
        minute: int = 0,
        quantity: float = 1,
        user: UUID = USER,
    ) -> schemas.Receipt:
        """Add a receipt with a line of quantity per item: (webshop id, category path)."""
        at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
        receipt = schemas.Receipt(
            id=len(self.receipts) + 1,
            user_id=user,
            purchased_at=at,
            store="AH Test",
            total_cents=total,
            discount_total_cents=0,
            stamps_cents=0,
            line_count=len(items or []),
        )
        self.receipts.append(receipt)
        for webshop_id, path in items or []:
            self.lines.append(
                schemas.Line(
                    id=len(self.lines) + 1,
                    receipt_id=receipt.id,
                    user_id=user,
                    purchased_at=at,
                    hq_id=webshop_id or 0,
                    webshop_id=webshop_id,
                    name=f"LINE {webshop_id}",
                    title=f"Product {webshop_id}",
                    image_url=None,
                    quantity=quantity,
                    weight_amount=None,
                    weight_unit=None,
                    unit_price_cents=None,
                    amount_cents=100,
                    sales_unit_size="1 stuk",
                    discount_share_cents=0,
                    net_cents=100,
                    deposit_cents=0,
                    discount_flag=None,
                    category_path=[schemas.CategoryNode(id=i, name=n) for i, n in path],
                    group=schemas.LineGroup(
                        key="ah:1", kind="ah", name="Groceries", color=None, rest=False
                    ),
                    drill_path=[],
                )
            )
        return receipt

    def habits(
        self, first: date | None = LONG_AGO, use_by: set[int] | None = None
    ) -> schemas.Habits:
        return habits(build_window(self.lines, self.receipts, END), first, use_by or set())


def _days_back(n: int) -> date:
    return END - timedelta(days=n)


def _filler(shop: Shop, count: int, total: int = 2000, *, offset: int = 4) -> None:
    """Trips on Wednesdays (END is a Sunday) without lines, to have enough trips for the
    big-shop and small-trip amounts. The first is offset days back."""
    for n in range(count):
        shop.trip(_days_back(7 * n + offset), total, hour=15)


def test_receipts_less_than_an_hour_apart_are_one_trip() -> None:
    shop = Shop()
    day = _days_back(3)
    shop.trip(day, 1000, hour=10)
    shop.trip(day, 500, hour=10, minute=50)
    # 50 minutes after the second: still the same trip, though 100 after the first.
    shop.trip(day, 200, hour=11, minute=40)
    shop.trip(day, 300, hour=12, minute=40)
    # Another buyer's receipt at the same time is their own trip; a return alone is none.
    shop.trip(day, 700, hour=10, minute=5, user=OTHER)
    shop.trip(day, -250, hour=15)
    trips = build_trips(shop.receipts)
    assert [(t.user_id, t.total_cents, len(t.receipts)) for t in trips] == [
        (USER, 1700, 3),
        (OTHER, 700, 1),
        (USER, 300, 1),
    ]


def test_buy_two_staples() -> None:
    shop = Shop()
    for n in range(20):
        day = _days_back(5 * n + 3)
        # Milk on 20 trips, one bottle at a time, every five days; 8 of them small trips.
        shop.trip(day, 800 if n < 8 else 2500, [(1, MILK)])
        # Cheese as often, but two at a time; bread and chicken one at a time.
        shop.trip(day, 2000, [(2, CHEESE)], hour=14, quantity=2)
        shop.trip(day, 2000, [(3, BREAD), (4, CHICKEN)], hour=16)
    for n in range(16):
        # Skyr on fewer trips than milk but more of them small: it comes first.
        shop.trip(_days_back(7 * n + 1), 900, [(5, SKYR)], hour=18)
    for n in range(14):
        shop.trip(_days_back(10 * n + 2), 1000, [(7, PASTA)], hour=19)
    # A purchase more than a year ago is outside the window.
    shop.trip(_days_back(400), 1000, [(1, MILK)])

    found = shop.habits(use_by={4})
    assert [s.name for s in found.staples] == ["Skyr met smaak", "Halfvolle melk"]
    skyr, milk = found.staples
    assert (milk.key, milk.webshop_id, milk.title) == ("category:12", 1, "Product 1")
    assert (milk.trips, milk.units, milk.single_share) == (20, 20, 1.0)
    assert milk.days_apart == 5
    assert (milk.small_trips, milk.big_shop_trips) == (8, 12)
    assert (skyr.trips, skyr.single_share, skyr.small_trips) == (16, 1.0, 16)


def test_two_products_of_one_kind_on_a_trip_are_not_one_at_a_time() -> None:
    # Two kinds of skyr on one receipt are two units.
    shop = Shop()
    for n in range(16):
        shop.trip(_days_back(7 * n + 1), 900, [(5, SKYR), (6, SKYR)])
    assert shop.habits().staples == []


def _big_sundays(shop: Shop, weeks: int, follow_ups: int) -> None:
    """A big shop each Sunday; the first follow_ups of them get a small trip the next day."""
    for n in range(weeks):
        sunday = _days_back(7 * n + 7)
        shop.trip(sunday, 6000, [(10, PASTA), (11, MILK)], hour=16)
        if n < follow_ups:
            shop.trip(
                sunday + timedelta(days=1),
                1200,
                [(12, SKYR), (13, LETTUCE), (14, PASTA), (15, CHICKEN)],
                hour=17,
            )


def test_after_the_big_shop() -> None:
    shop = Shop()
    _big_sundays(shop, 12, 6)
    _filler(shop, 40)
    # A big shop today is left out: its follow-up hours have not passed.
    shop.trip(END, 5000, [(10, PASTA)], hour=9)
    found = shop.habits(use_by={15}).follow_ups
    assert found is not None
    assert (found.big_shops, found.followed, found.share) == (12, 6, 0.5)
    # The follow-up trips are followed by a big shop only, which is no follow-up.
    assert found.other_share == 0.0
    assert found.average_cents == 1200
    # Lettuce goes off, chicken has a use-by date and pasta was in the big shop already.
    assert [(i.name, i.trips, i.webshop_id) for i in found.items] == [("Skyr met smaak", 6, 12)]


def test_after_the_big_shop_needs_ten_big_shops() -> None:
    shop = Shop()
    _big_sundays(shop, 9, 9)
    _filler(shop, 40)
    assert shop.habits().follow_ups is None


def test_follow_up_items_need_three_trips() -> None:
    shop = Shop()
    _big_sundays(shop, 12, 2)
    _filler(shop, 40)
    found = shop.habits().follow_ups
    assert found is not None and found.items == []


def test_rhythm_now_and_a_year_earlier() -> None:
    shop = Shop()
    for n in range(13):
        sunday = _days_back(7 * n)
        shop.trip(sunday, 5000, hour=10)
        shop.trip(sunday - timedelta(days=4), 1000)
        # Two receipts on one Wednesday morning, two hours apart: two trips, one day.
        shop.trip(sunday - timedelta(days=4), 1000, hour=13)
        earlier = sunday - timedelta(days=364)
        for back in (0, 2, 4, 5):
            shop.trip(earlier - timedelta(days=back), 2000)
    # Older trips of the window, outside the thirteen weeks.
    _filler(shop, 20, offset=100)
    found = shop.habits().rhythm
    assert found is not None
    assert (found.big_shops, found.big_shop_weekday, found.big_shop_day_count) == (13, 6, 13)
    assert (found.now.start, found.now.end) == (date(2026, 8, 24), END)
    assert (found.now.trips_per_week, found.now.days_per_week) == (3, 2)
    assert found.now.spend_per_week_cents == 7000
    assert found.year_before is not None
    assert (found.year_before.start, found.year_before.end) == (
        date(2025, 8, 25),
        date(2025, 11, 23),
    )
    assert (found.year_before.trips_per_week, found.year_before.days_per_week) == (4, 4)
    assert found.year_before.spend_per_week_cents == 8000


def test_rhythm_without_a_year_of_history_or_a_usual_day() -> None:
    shop = Shop()
    for n in range(12):
        # Big shops spread over the week: no day stands out.
        shop.trip(_days_back(n * 8), 5000)
    for n in range(38):
        shop.trip(_days_back(n * 8 + 3), 1000, hour=15)
    found = shop.habits(first=_days_back(100)).rhythm
    assert found is not None
    assert found.year_before is None
    assert found.big_shop_weekday is None
    # Fewer than twelve weeks of receipts: no rhythm at all.
    assert shop.habits(first=_days_back(70)).rhythm is None


def test_small_trips() -> None:
    shop = Shop()
    shop.trip(_days_back(1), 1000, [(20, CHIPS), (21, MILK), (22, [])])
    shop.trip(_days_back(2), 1400, [(20, CHIPS)])
    for back in range(3, 14):
        shop.trip(_days_back(back), 3000, hour=9)
        shop.trip(_days_back(back), 3000, hour=15)
    found = shop.habits(first=_days_back(13)).small_trips
    assert found is not None
    assert (found.trips, found.share_of_trips) == (2, 2 / 24)
    assert found.per_week == pytest.approx(1.0)
    assert (found.spent_cents, found.average_cents) == (2400, 1200)
    assert found.share_of_spend == pytest.approx(2400 / 68400)
    # Two of the three lines with a category are chips; the line without one is ignored.
    assert found.treat_share == pytest.approx(2 / 3)


def test_small_trips_need_twenty_trips() -> None:
    shop = Shop()
    for back in range(19):
        shop.trip(_days_back(back), 500 + 100 * back)
    found = shop.habits(first=_days_back(30))
    assert (found.small_trip_cents, found.small_trips) == (None, None)


def test_no_trips() -> None:
    found = Shop().habits(first=None)
    assert found.trips == 0
    assert (found.staples, found.follow_ups, found.rhythm, found.small_trips) == (
        [],
        None,
        None,
        None,
    )


def test_storage_is_needed_for_follow_ups_and_frequent_items_only() -> None:
    shop = Shop()
    _big_sundays(shop, 3, 1)
    for n in range(15):
        shop.trip(_days_back(3 * n + 2), 2500, [(30, PASTA)], hour=8)
    shop.trip(_days_back(5), 2500, [(31, CHEESE)], hour=20)
    _filler(shop, 35, offset=4)
    # The follow-up's products, and every product of spaghetti, bought on 18 trips.
    assert storage_needed(build_window(shop.lines, shop.receipts, END)) == {10, 12, 13, 14, 15, 30}


def _shop_of(amounts: list[tuple[int, int]]) -> Shop:
    """A shop with count trips of each total, one a day."""
    shop = Shop()
    n = 0
    for total, count in amounts:
        for _ in range(count):
            n += 1
            shop.trip(_days_back(n), total)
    return shop


def test_big_and_small_follow_the_persons_own_trips() -> None:
    # A low spender: the 80th percentile is under the floor, so the floor is the big shop.
    low = build_trips(_shop_of([(1200, 30), (1800, 15), (3000, 5)]).receipts)
    assert thresholds(low) == (2500, 1200)
    # A high spender: the big shop is far above the floor and small stays at its cap.
    high = build_trips(_shop_of([(4000, 20), (7000, 20), (9000, 10)]).receipts)
    assert thresholds(high) == (7000, 1500)
    # Many cheap trips: small is the 30th percentile, under its cap.
    cheap = build_trips(_shop_of([(600, 20), (3000, 30)]).receipts)
    assert thresholds(cheap) == (3000, 600)


def test_thresholds_need_enough_trips() -> None:
    assert thresholds(build_trips(_shop_of([(1000, 19)]).receipts)) == (None, None)
    assert thresholds(build_trips(_shop_of([(1000, 49)]).receipts)) == (None, 1000)
    assert thresholds(build_trips(_shop_of([(1000, 50)]).receipts)) == (2500, 1000)


def test_a_household_with_big_trips_has_follow_ups_that_can_happen() -> None:
    # Every trip costs 60 euro or more, so a fixed 40 euro would make all of them big
    # shops. The big shop is the top fifth, and the cheaper trips after it follow it up.
    shop = Shop()
    for n in range(40):
        shop.trip(_days_back(5 * n + 6), 9000 + 100 * n, hour=10)
        if n >= 20:
            shop.trip(_days_back(5 * n + 5), 6000, hour=11)
    for n in range(20):
        shop.trip(_days_back(5 * n + 1), 7000, hour=18)
    found = shop.habits()
    assert found.big_shop_cents == 11300
    assert found.follow_ups is not None
    assert (found.follow_ups.big_shops, found.follow_ups.followed) == (17, 17)


def test_a_low_spender_gets_big_shops_from_a_floor() -> None:
    shop = Shop()
    for n in range(60):
        shop.trip(_days_back(n * 5), 1500 + 50 * (n % 10))
    for n in range(12):
        shop.trip(_days_back(n * 20 + 2), 3000, hour=16)
    found = shop.habits()
    assert found.big_shop_cents == 2500
    assert found.rhythm is not None
    assert found.rhythm.big_shops == 12


def test_rhythm_divides_by_the_weeks_covered() -> None:
    shop = Shop()
    # Exactly twelve weeks of receipts: 24 trips are 2 a week, not 24 / 13.
    for n in range(24):
        shop.trip(_days_back(n * 3 + 1), 2000)
    found = shop.habits(first=_days_back(12 * 7 - 1)).rhythm
    assert found is not None
    assert found.now.trips_per_week == pytest.approx(2.0)
    assert found.year_before is None


def test_staples_need_small_trips_and_are_not_perishable() -> None:
    shop = Shop()
    for n in range(20):
        # Milk and lettuce on trips that are no small trips.
        shop.trip(_days_back(6 * n + 1), 3000, [(1, MILK), (2, LETTUCE)], hour=9)
    for n in range(15):
        # Skyr on 15 trips, 5 of them small; lettuce is on those small trips too.
        items: list[tuple[int | None, Path]] = [(3, SKYR)]
        if n < 5:
            items.append((2, LETTUCE))
        shop.trip(_days_back(6 * n + 5), 500 if n < 5 else 3000, items, hour=9)
    found = shop.habits()
    assert [s.name for s in found.staples] == ["Skyr met smaak"]
