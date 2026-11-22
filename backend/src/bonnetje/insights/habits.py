"""Shopping habits: staples to buy two of, trips after a big shop, the weekly rhythm and
small trips.

Everything works on trips. Receipts of one buyer less than HABIT_TRIP_MINUTES apart are one
trip, at the time of the first, with their totals summed; a receipt with a total of 0 or less
(a deposit return on its own) is no trip. What is big or small is relative to the scope's own
trips in the window: a big shop is a trip of at least the HABIT_BIG_SHOP_PERCENTILE of the
trip totals, but not under HABIT_BIG_SHOP_FLOOR_CENTS, and only with HABIT_BIG_SHOP_MIN_TRIPS
trips. A small trip is one below the HABIT_SMALL_TRIP_PERCENTILE of the trip totals, but not
above HABIT_SMALL_TRIP_CENTS, and only with HABIT_SMALL_MIN_TRIPS trips. A follow-up is a trip
that is not a big shop, within HABIT_FOLLOW_UP_HOURS after a big shop. Days and weekdays are
Amsterdam's. The habits look back HABIT_WINDOW_DAYS days; the rhythm compares the last
HABIT_RHYTHM_WEEKS weeks with the same weeks 52 weeks earlier.

Items are AH subcategories (the deepest category of a line), or the product itself when it
has no category, so two brands of milk count as one item. An item is perishable when the
product's storage text says it has a use-by date ("te gebruiken tot"), or it is fresh bread,
fresh herbs, lettuce, berries or a fresh ("vers") juice. Perishables are never suggested for
the follow-up list, and staples that are mostly perishable or bakery products are left out.

Treats are the categories of snacks, sweets, soft drinks, beer and wine, plus iced coffee,
croissants, luxury desserts and ice cream tubs.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import ceil
from statistics import median
from uuid import UUID

from sqlalchemy import ARRAY, BigInteger, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.analytics import config
from bonnetje.api import schemas
from bonnetje.periods import AMSTERDAM, amsterdam_range

USE_BY_TEXT = "te gebruiken tot"
BAKERY = "Bakkerij"
FRESH_BREAD_WORDS = (
    "brood",
    "bol",
    "croissant",
    "focaccia",
    "pistolet",
    "baguette",
    "ciabatta",
    "flatbread",
    "krentenbol",
    "appelflap",
    "taart",
)
FRESH_LEAVES = frozenset({"verse kruiden", "sla", "aardbeien", "blauwe bessen", "frambozen"})
TREAT_TOPS = frozenset(
    {
        "Koek, snoep, chocolade",
        "Borrel, chips, snacks",
        "Tussendoortjes",
        "Frisdrank, sappen, water",
        "Bier, wijn, aperitieven",
    }
)
TREAT_LEAVES = frozenset({"IJskoffie", "Verse en afbakcroissants", "Luxe toetjes", "Roomijs pints"})
# A staple is left out when at least this share of its lines are perishable.
USE_BY_SHARE = 0.5
DAYS_PER_WEEK = 7
# The rhythm's earlier weeks are this many days before: 52 weeks, so weekdays match.
YEAR_DAYS = 364

type ReceiptKey = tuple[UUID, int]


@dataclass(eq=False)
class Trip:
    """One trip: receipts of one buyer close together. Compared by identity.

    big and small are set by build_window, from the trips of its window.
    """

    user_id: UUID
    start: datetime
    total_cents: int
    receipts: set[ReceiptKey] = field(default_factory=set)
    big: bool = False
    small: bool = False

    @property
    def day(self) -> date:
        """The Amsterdam day the trip started."""
        return self.start.astimezone(AMSTERDAM).date()


def build_trips(receipts: Iterable[schemas.Receipt]) -> list[Trip]:
    """Merge receipts into trips.

    :param receipts: The receipts, in any order.
    :return: The trips, oldest first.
    """
    by_user: dict[UUID, list[schemas.Receipt]] = defaultdict(list)
    for receipt in receipts:
        if receipt.total_cents > 0:
            by_user[receipt.user_id].append(receipt)
    gap = timedelta(minutes=config.HABIT_TRIP_MINUTES)
    trips: list[Trip] = []
    for user_id, own in by_user.items():
        own.sort(key=lambda r: (r.purchased_at, r.id))
        current: Trip | None = None
        last: datetime | None = None
        for receipt in own:
            if current is None or last is None or receipt.purchased_at - last >= gap:
                current = Trip(user_id, receipt.purchased_at, 0)
                trips.append(current)
            current.total_cents += receipt.total_cents
            current.receipts.add((user_id, receipt.id))
            last = receipt.purchased_at
    trips.sort(key=lambda t: (t.start, str(t.user_id)))
    return trips


def item_of(line: schemas.Line) -> tuple[str, str]:
    """Return the item a line counts toward.

    :param line: The line.
    :return: The item's key and name: its deepest category, else the product.
    """
    if line.category_path:
        leaf = line.category_path[-1]
        return f"category:{leaf.id}", leaf.name
    name = line.title or line.name
    if line.webshop_id is not None:
        return f"product:{line.webshop_id}", name
    return f"hq:{line.hq_id}", name


def perishable(line: schemas.Line, use_by: set[int]) -> bool:
    """Tell whether a line's product goes off soon.

    :param line: The line.
    :param use_by: The products whose storage text names a use-by date.
    :return: True for a use-by product, fresh bread, fresh herbs, lettuce, berries and
        fresh juice.
    """
    if line.webshop_id is not None and line.webshop_id in use_by:
        return True
    if not line.category_path:
        return False
    top = line.category_path[0].name
    leaf = line.category_path[-1].name.lower()
    if top == BAKERY and not leaf.startswith("bak") and any(w in leaf for w in FRESH_BREAD_WORDS):
        return True
    return leaf in FRESH_LEAVES or "(vers)" in leaf


def is_treat(line: schemas.Line) -> bool:
    """Tell whether a line is a snack, sweet, drink or other treat.

    :param line: The line.
    :return: True when its top category or deepest category is a treat.
    """
    if not line.category_path:
        return False
    return line.category_path[0].name in TREAT_TOPS or line.category_path[-1].name in TREAT_LEAVES


@dataclass
class Window:
    """The trips of the habits window, their lines, and the follow-ups of each big shop."""

    start: date
    end: date
    upper: datetime
    all_trips: list[Trip]
    trips: list[Trip]
    big_cents: int | None
    small_cents: int | None
    lines_of: dict[Trip, list[schemas.Line]]
    follow_ups: dict[Trip, list[Trip]]


def _settled(trip: Trip, upper: datetime) -> bool:
    """Whether the follow-up hours after a trip lie within the window."""
    return trip.start + timedelta(hours=config.HABIT_FOLLOW_UP_HOURS) <= upper


def _following(trips: list[Trip], index: int) -> list[Trip]:
    """The trips that are not big shops within the follow-up hours after trips[index]."""
    limit = trips[index].start + timedelta(hours=config.HABIT_FOLLOW_UP_HOURS)
    found: list[Trip] = []
    for later in trips[index + 1 :]:
        if later.start > limit:
            break
        if not later.big:
            found.append(later)
    return found


def _percentile(sorted_totals: list[int], share: float) -> int:
    """The nearest-rank percentile of a sorted, non-empty list."""
    return sorted_totals[max(ceil(share * len(sorted_totals)), 1) - 1]


def thresholds(trips: list[Trip]) -> tuple[int | None, int | None]:
    """Work out what counts as a big shop and a small trip among some trips.

    :param trips: The trips of the window.
    :return: The least total of a big shop, None with fewer than HABIT_BIG_SHOP_MIN_TRIPS
        trips; and the total a small trip stays below, None with fewer than
        HABIT_SMALL_MIN_TRIPS trips.
    """
    totals = sorted(trip.total_cents for trip in trips)
    big = small = None
    if len(totals) >= config.HABIT_BIG_SHOP_MIN_TRIPS:
        big = max(
            config.HABIT_BIG_SHOP_FLOOR_CENTS, _percentile(totals, config.HABIT_BIG_SHOP_PERCENTILE)
        )
    if len(totals) >= config.HABIT_SMALL_MIN_TRIPS:
        small = min(
            config.HABIT_SMALL_TRIP_CENTS, _percentile(totals, config.HABIT_SMALL_TRIP_PERCENTILE)
        )
    return big, small


def build_window(lines: list[schemas.Line], receipts: list[schemas.Receipt], end: date) -> Window:
    """Build the trips of the habits window once, for storage_needed and habits.

    :param lines: The counted lines of the window's days.
    :param receipts: The counted receipts from rhythm_start(end) up to end.
    :param end: The last day of the window.
    :return: The window, with its trips marked big or small.
    """
    start = end - timedelta(days=config.HABIT_WINDOW_DAYS - 1)
    lower, upper = amsterdam_range(start, end)
    all_trips = build_trips(receipts)
    trips = [trip for trip in all_trips if lower <= trip.start < upper]
    big_cents, small_cents = thresholds(trips)
    for trip in trips:
        trip.big = big_cents is not None and trip.total_cents >= big_cents
        trip.small = small_cents is not None and trip.total_cents < small_cents
    trip_of = {key: trip for trip in trips for key in trip.receipts}
    lines_of: dict[Trip, list[schemas.Line]] = {trip: [] for trip in trips}
    for line in lines:
        trip = trip_of.get((line.user_id, line.receipt_id))
        if trip is not None:
            lines_of[trip].append(line)
    follow_ups = {
        trip: _following(trips, index) for index, trip in enumerate(trips) if _settled(trip, upper)
    }
    return Window(start, end, upper, all_trips, trips, big_cents, small_cents, lines_of, follow_ups)


def storage_needed(window: Window) -> set[int]:
    """Return the products whose storage text the habits need.

    :param window: The window from build_window.
    :return: The webshop ids of the products on follow-up trips and of the items bought
        often enough to be a staple.
    """
    needed: set[int] = set()
    trips_of: dict[str, set[Trip]] = defaultdict(set)
    for trip, own in window.lines_of.items():
        for line in own:
            trips_of[item_of(line)[0]].add(trip)
    follow_up_trips = {
        later for trip, found in window.follow_ups.items() if trip.big for later in found
    }
    for trip, own in window.lines_of.items():
        for line in own:
            if line.webshop_id is None:
                continue
            if trip in follow_up_trips or len(trips_of[item_of(line)[0]]) >= (
                config.HABIT_STAPLE_MIN_TRIPS
            ):
                needed.add(line.webshop_id)
    return needed


USE_BY_SQL = text(
    """
    select webshop_id from product
    where webshop_id = any(:ids) and ah_format = 'product.gql.2'
      and case when jsonb_typeof(raw #> '{tradeItem,storage,instructions}') = 'array'
        then exists (
          select 1 from jsonb_array_elements(raw #> '{tradeItem,storage,instructions}') as item
          where jsonb_typeof(item) = 'string' and lower(item #>> '{}') like :pattern
        )
        else false end
    """
).bindparams(bindparam("ids", type_=ARRAY(BigInteger)))


async def use_by_products(session: AsyncSession, webshop_ids: set[int]) -> set[int]:
    """Find the products whose storage text names a use-by date.

    The test runs in the database, so the stored product responses stay there.

    :param session: Any session; products are shared.
    :param webshop_ids: The products to check.
    :return: Those whose storage instructions say "te gebruiken tot".
    """
    if not webshop_ids:
        return set()
    rows = await session.execute(
        USE_BY_SQL, {"ids": sorted(webshop_ids), "pattern": f"%{USE_BY_TEXT}%"}
    )
    return {webshop_id for (webshop_id,) in rows}


def _examples(lines: Iterable[tuple[str, schemas.Line, Trip]]) -> dict[str, tuple[int | None, str]]:
    """The product bought on the most trips per item, with its newest title."""
    trips: dict[str, dict[tuple[str, int], set[Trip]]] = defaultdict(lambda: defaultdict(set))
    titles: dict[tuple[str, int], tuple[int | None, str]] = {}
    for key, line, trip in lines:
        product = ("w", line.webshop_id) if line.webshop_id is not None else ("h", line.hq_id)
        trips[key][product].add(trip)
        titles[product] = (line.webshop_id, line.title or line.name)
    return {
        key: titles[max(products, key=lambda p: (len(products[p]), p))]
        for key, products in trips.items()
    }


def _staples(window: Window, use_by: set[int]) -> list[schemas.HabitStaple]:
    follow_up_trips = {
        later for trip, found in window.follow_ups.items() if trip.big for later in found
    }
    by_item: dict[str, dict[Trip, list[schemas.Line]]] = defaultdict(lambda: defaultdict(list))
    names: dict[str, str] = {}
    flat: list[tuple[str, schemas.Line, Trip]] = []
    for trip, own in window.lines_of.items():
        for line in own:
            key, name = item_of(line)
            by_item[key][trip].append(line)
            names[key] = name
            flat.append((key, line, trip))
    examples = _examples(flat)
    found: list[schemas.HabitStaple] = []
    for key, by_trip in by_item.items():
        if len(by_trip) < config.HABIT_STAPLE_MIN_TRIPS:
            continue
        item_lines = [line for own in by_trip.values() for line in own]
        if any(line.category_path and line.category_path[0].name == BAKERY for line in item_lines):
            continue
        off_soon = sum(1 for line in item_lines if perishable(line, use_by))
        if off_soon >= USE_BY_SHARE * len(item_lines):
            continue
        singles = sum(
            1
            for own in by_trip.values()
            if all(line.weight_amount is None for line in own)
            and sum(line.quantity for line in own) == 1
        )
        single_share = singles / len(by_trip)
        if single_share < config.HABIT_STAPLE_MIN_SINGLE:
            continue
        days = sorted({trip.day for trip in by_trip})
        gaps = [(later - earlier).days for earlier, later in zip(days, days[1:], strict=False)]
        small_trips = sum(1 for trip in by_trip if trip.small or trip in follow_up_trips)
        if small_trips < config.HABIT_STAPLE_MIN_SMALL_TRIPS:
            continue
        webshop_id, title = examples[key]
        found.append(
            schemas.HabitStaple(
                key=key,
                name=names[key],
                webshop_id=webshop_id,
                title=title,
                trips=len(by_trip),
                units=sum(
                    line.quantity if line.weight_amount is None else 1 for line in item_lines
                ),
                single_share=single_share,
                days_apart=median(gaps) if gaps else None,
                big_shop_trips=sum(1 for trip in by_trip if trip.big),
                small_trips=small_trips,
            )
        )
    found.sort(key=lambda s: (-s.small_trips, -s.trips, s.name))
    return found[: config.HABIT_STAPLES]


def _follow_ups(window: Window, use_by: set[int]) -> schemas.HabitFollowUps | None:
    big_shops = [trip for trip in window.follow_ups if trip.big]
    if len(big_shops) < config.HABIT_MIN_BIG_SHOPS:
        return None
    others = [trip for trip in window.follow_ups if not trip.big]
    followed = [trip for trip in big_shops if window.follow_ups[trip]]
    later_trips = {later for trip in big_shops for later in window.follow_ups[trip]}
    item_trips: dict[str, set[Trip]] = defaultdict(set)
    names: dict[str, str] = {}
    flat: list[tuple[str, schemas.Line, Trip]] = []
    for trip in big_shops:
        in_big = {item_of(line)[0] for line in window.lines_of[trip]}
        for later in window.follow_ups[trip]:
            for line in window.lines_of[later]:
                key, name = item_of(line)
                if key in in_big or perishable(line, use_by):
                    continue
                item_trips[key].add(later)
                names[key] = name
                flat.append((key, line, later))
    examples = _examples(flat)
    items = [
        schemas.HabitFollowUpItem(
            key=key,
            name=names[key],
            webshop_id=examples[key][0],
            title=examples[key][1],
            trips=len(found),
        )
        for key, found in item_trips.items()
        if len(found) >= config.HABIT_FOLLOW_UP_MIN_TRIPS
    ]
    items.sort(key=lambda item: (-item.trips, item.name))
    other_followed = sum(1 for trip in others if window.follow_ups[trip])
    return schemas.HabitFollowUps(
        big_shops=len(big_shops),
        followed=len(followed),
        share=len(followed) / len(big_shops),
        other_share=other_followed / len(others) if others else None,
        average_cents=round(sum(t.total_cents for t in later_trips) / len(later_trips))
        if later_trips
        else None,
        items=items[: config.HABIT_FOLLOW_UP_ITEMS],
    )


def _weeks(trips: list[Trip], start: date, end: date, first_purchase: date) -> schemas.HabitWeeks:
    inside = [trip for trip in trips if start <= trip.day <= end]
    covered = (end - max(start, first_purchase)).days + 1
    weeks = min(config.HABIT_RHYTHM_WEEKS, covered / DAYS_PER_WEEK)
    return schemas.HabitWeeks(
        start=start,
        end=end,
        trips_per_week=len(inside) / weeks,
        days_per_week=len({trip.day for trip in inside}) / weeks,
        spend_per_week_cents=round(sum(trip.total_cents for trip in inside) / weeks),
    )


def rhythm_start(end: date) -> date:
    """Return the first day of receipts the rhythm needs.

    :param end: The last day of the window.
    :return: The first day of the same weeks a year earlier.
    """
    return end - timedelta(days=DAYS_PER_WEEK * config.HABIT_RHYTHM_WEEKS - 1 + YEAR_DAYS)


def _rhythm(window: Window, first_purchase: date | None) -> schemas.HabitRhythm | None:
    end = window.end
    needed = end - timedelta(days=DAYS_PER_WEEK * config.HABIT_RHYTHM_MIN_WEEKS - 1)
    if first_purchase is None or first_purchase > needed:
        return None
    start = end - timedelta(days=DAYS_PER_WEEK * config.HABIT_RHYTHM_WEEKS - 1)
    before_start = start - timedelta(days=YEAR_DAYS)
    year_before = None
    if first_purchase <= before_start:
        year_before = _weeks(
            window.all_trips, before_start, end - timedelta(days=YEAR_DAYS), first_purchase
        )
    big_shops = [trip for trip in window.trips if trip.big]
    per_day = [0] * DAYS_PER_WEEK
    for trip in big_shops:
        per_day[trip.day.weekday()] += 1
    most = max(per_day)
    weekday: int | None = per_day.index(most)
    if (
        len(big_shops) < config.HABIT_MIN_BIG_SHOPS
        or per_day.count(most) > 1
        or most < config.HABIT_BIG_DAY_MIN_SHARE * len(big_shops)
    ):
        weekday = None
    return schemas.HabitRhythm(
        big_shops=len(big_shops),
        big_shop_weekday=weekday,
        big_shop_day_count=most if weekday is not None else 0,
        now=_weeks(window.trips, start, end, first_purchase),
        year_before=year_before,
    )


def _small_trips(window: Window, first_purchase: date | None) -> schemas.HabitSmallTrips | None:
    if not window.trips or window.small_cents is None:
        return None
    small = [trip for trip in window.trips if trip.small]
    total = sum(trip.total_cents for trip in window.trips)
    spent = sum(trip.total_cents for trip in small)
    since = max(window.start, first_purchase) if first_purchase else window.start
    weeks = ((window.end - since).days + 1) / DAYS_PER_WEEK
    categorised = treats = 0
    for trip in small:
        for line in window.lines_of[trip]:
            if line.category_path:
                categorised += line.net_cents
                if is_treat(line):
                    treats += line.net_cents
    return schemas.HabitSmallTrips(
        trips=len(small),
        share_of_trips=len(small) / len(window.trips),
        per_week=len(small) / weeks if weeks > 0 else 0.0,
        spent_cents=spent,
        share_of_spend=spent / total if total > 0 else 0.0,
        average_cents=round(spent / len(small)) if small else None,
        treat_share=treats / categorised if categorised > 0 else None,
    )


def habits(window: Window, first_purchase: date | None, use_by: set[int]) -> schemas.Habits:
    """Work out a scope's shopping habits.

    :param window: The window from build_window.
    :param first_purchase: The Amsterdam day of the scope's first counted receipt, None
        without receipts.
    :param use_by: The products whose storage text names a use-by date, from
        use_by_products for storage_needed.
    :return: The habits.
    """
    return schemas.Habits(
        window_from=window.start,
        window_to=window.end,
        trips=len(window.trips),
        big_shop_cents=window.big_cents,
        small_trip_cents=window.small_cents,
        follow_up_hours=config.HABIT_FOLLOW_UP_HOURS,
        staples=_staples(window, use_by),
        follow_ups=_follow_ups(window, use_by),
        rhythm=_rhythm(window, first_purchase),
        small_trips=_small_trips(window, first_purchase),
    )
