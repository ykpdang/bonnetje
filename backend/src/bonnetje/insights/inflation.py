"""Personal inflation: what a fixed basket of the scope's products costs now.

The current window is the last WINDOW_MONTHS months up to the period's end, or up to today for a
period still going on; the base window is the same days a year earlier. The basket holds the
products bought in both windows on the same basis. A product's price in a window is the
median of its shelf prices there, per kg or litre when known and else per item of the same
pack size. Its weight is its share of the basket's spend in the base window.

A shelf price is the regular price before bonus, so neither bonus nor the number bought
changes it, and one purchase in a window already gives the product's price there. Asking for
more purchases per window would leave out most of what a household buys, and a smaller basket
swings more from one month to the next.

The change is the weighted average of the price ratios, minus 1. With fewer than MIN_PRODUCTS
products, or a basket that made up less than MIN_COVERAGE of the base window's spending, the
basket says too little and there is no result.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from bonnetje.api import schemas
from bonnetje.api.schemas import PriceBasis
from bonnetje.insights.basis import price_point
from bonnetje.periods import AMSTERDAM, PeriodKind, period_for

WINDOW_MONTHS = 3
MIN_PRODUCTS = 10
MIN_COVERAGE = 0.2
TOP_CONTRIBUTORS = 5

type Window = tuple[date, date]


@dataclass(frozen=True)
class BasketChange:
    change: float
    products: int
    coverage: float
    contributors: list[schemas.InflationProduct]


def add_months(day: date, months: int) -> date:
    """Return the same day some months later or earlier, or the month's last day if shorter.

    :param day: The day.
    :param months: How many months to move; negative goes back.
    :return: The day.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    last = period_for("month", date(year, month + 1, 1)).end.day
    return date(year, month + 1, min(day.day, last))


def windows(kind: PeriodKind, day: date, today: date) -> tuple[Window, Window] | None:
    """Return the current and base windows for a period.

    :param kind: The period kind; the windows are the last WINDOW_MONTHS months of the period.
    :param day: Any day in the period.
    :param today: Today in Amsterdam.
    :return: ((current from, current to), (base from, base to)), all days included; None for
        a period that has not started.
    """
    period = period_for(kind, day)
    if period.start > today:
        return None
    after = min(period.end, today) + timedelta(days=1)
    current = (add_months(after, -WINDOW_MONTHS), after - timedelta(days=1))
    base = (add_months(after, -WINDOW_MONTHS - 12), add_months(after, -12) - timedelta(days=1))
    return current, base


type Points = dict[int, dict[str, list[tuple[date, int]]]]


def _points(lines: list[schemas.Line]) -> tuple[Points, dict[tuple[int, str], PriceBasis]]:
    points: Points = defaultdict(lambda: defaultdict(list))
    units: dict[tuple[int, str], PriceBasis] = {}
    for item in lines:
        point = price_point(item)
        if item.webshop_id is None or point is None:
            continue
        day = item.purchased_at.astimezone(AMSTERDAM).date()
        points[item.webshop_id][point.basis].append((day, point.cents))
        units[(item.webshop_id, point.basis)] = point.unit
    return points, units


def basket_change(base: list[schemas.Line], current: list[schemas.Line]) -> BasketChange | None:
    """Work out how much the basket of products bought in both windows changed in price.

    :param base: The lines of the base window.
    :param current: The lines of the current window.
    :return: The change, or None when the basket is too small or covers too little.
    """
    total_spend = sum(item.net_cents for item in base)
    if total_spend <= 0:
        return None
    before_points, units = _points(base)
    now_points, _ = _points(current)
    spend: dict[int, int] = defaultdict(int)
    titles: dict[int, str] = {}
    for item in [*base, *current]:
        if item.webshop_id is not None:
            titles[item.webshop_id] = item.title or item.name
    for item in base:
        if item.webshop_id is not None:
            spend[item.webshop_id] += item.net_cents

    chosen: list[tuple[int, str, float, float]] = []
    for webshop_id, bases in before_points.items():
        if spend[webshop_id] <= 0:
            continue
        shared = [basis for basis in bases if basis in now_points.get(webshop_id, {})]
        if not shared:
            continue
        basis = max(shared, key=lambda b: (len(bases[b]) + len(now_points[webshop_id][b]), b))
        before = float(median(cents for _, cents in bases[basis]))
        now = float(median(cents for _, cents in now_points[webshop_id][basis]))
        chosen.append((webshop_id, basis, before, now))

    basket_spend = sum(spend[webshop_id] for webshop_id, *_ in chosen)
    coverage = basket_spend / total_spend
    if len(chosen) < MIN_PRODUCTS or coverage < MIN_COVERAGE:
        return None

    products: list[schemas.InflationProduct] = []
    change = -1.0
    for webshop_id, basis, before, now in chosen:
        weight = spend[webshop_id] / basket_spend
        ratio = now / before
        change += weight * ratio
        products.append(
            schemas.InflationProduct(
                webshop_id=webshop_id,
                title=titles[webshop_id],
                unit=units[(webshop_id, basis)],
                before_cents=round(before),
                now_cents=round(now),
                change=ratio - 1,
                weight=weight,
                contribution=weight * (ratio - 1),
            )
        )
    moved = [item for item in products if item.contribution != 0]
    moved.sort(key=lambda item: (-abs(item.contribution), item.title))
    return BasketChange(change, len(chosen), coverage, moved[:TOP_CONTRIBUTORS])
