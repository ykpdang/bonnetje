"""Rule-based checks for the spending findings on the overview page.

Each detector is a function from an AnalyticsInput to scored findings, so another kind of
detector, such as a trained model, can join DETECTORS later. A score is the finding's euro
effect over the length of the period, in cents. run_detectors puts the "spent more than
usual" finding first and ranks the rest by score. docs/anomalies.md describes the rules in
plain words; the thresholds are in bonnetje.analytics.config.

A period in progress ends today: its spend so far is compared with full earlier periods.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from math import floor
from statistics import median

from bonnetje.analytics import config
from bonnetje.api import schemas
from bonnetje.periods import AMSTERDAM, Period, period_for, previous_periods
from bonnetje.prices import units_bought
from bonnetje.sizes import parse_size

_MAD_SCALE = 1.4826
_MONTHS_PER_YEAR = 12


def _today() -> date:
    return datetime.now(AMSTERDAM).date()


@dataclass(frozen=True)
class AnalyticsInput:
    """What the detectors look at.

    :param period: The period to find findings in.
    :param lines: The scope's lines from history_start to the end of the period, oldest
        first. Groups are the viewer's.
    :param receipts: The scope's receipts in the same days, in any order.
    :param first_purchase: The Amsterdam day of the scope's first receipt; None without
        receipts.
    :param today: Today in Amsterdam; a period in progress ends on it.
    """

    period: Period
    lines: list[schemas.Line]
    receipts: list[schemas.Receipt]
    first_purchase: date | None
    today: date = field(default_factory=_today)


type Scored = tuple[float, schemas.Finding]
type Detector = Callable[[AnalyticsInput], list[Scored]]


def _year_before(day: date) -> date:
    """Return the same date a year earlier; 29 February becomes the 28th.

    :raises OverflowError: For a day in year 1.
    """
    if day.year == 1:
        raise OverflowError("no year before year 1")
    if day.month == 2 and day.day == 29:
        return date(day.year - 1, 2, 28)
    return day.replace(year=day.year - 1)


def history_periods(period: Period) -> list[Period]:
    """Return the periods a period's spend may be compared against.

    The detectors use the ones that start on or after the first purchase.

    :param period: The period to check.
    :return: HISTORY_PERIODS weeks or months, or YEAR_HISTORY_PERIODS years, newest first.
    :raises OverflowError: When the history starts before 0001-01-01.
    """
    count = config.YEAR_HISTORY_PERIODS if period.kind == "year" else config.HISTORY_PERIODS
    return previous_periods(period, count)


def history_start(period: Period) -> date:
    """Return the first day the detectors need lines and receipts for.

    That is the earliest of the start of history_periods, the start of the same month last
    year and LINES_HISTORY_DAYS before the period.

    :param period: The period to check.
    :return: The day.
    :raises OverflowError: When the history starts before 0001-01-01.
    """
    oldest = history_periods(period)[-1].start
    same_month = period_for("month", _year_before(period.start)).start
    lines = period.start - timedelta(days=config.LINES_HISTORY_DAYS)
    return min(oldest, same_month, lines)


def _day(at: datetime) -> date:
    return at.astimezone(AMSTERDAM).date()


def _round(value: float | Decimal) -> int:
    return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _end(inp: AnalyticsInput) -> date:
    return min(inp.period.end, inp.today)


def _length(period: Period) -> int:
    return (period.end - period.start).days + 1


def _mad(values: Sequence[float], middle: float) -> float:
    return median([abs(x - middle) for x in values])


def _title(line: schemas.Line) -> str:
    return line.title or line.name


# R1 and R2: spent more than usual, and category spikes


@dataclass
class _GroupSpend:
    """One top-level group's net spend in the period and in each history period."""

    group: schemas.LineGroup
    past: list[int]
    current: int = 0
    products: dict[int, tuple[str, int]] = field(default_factory=dict)
    # The period's net spend in the group per receipt id.
    receipts: dict[int, int] = field(default_factory=dict)


def detect_spending(inp: AnalyticsInput) -> list[Scored]:
    """Find a period that cost far more than usual, and months where one group did.

    The history periods are the history_periods that start on or after the first purchase;
    at least MIN_HISTORY_PERIODS are needed. A period's total is the sum of its receipt
    totals. A group's spend is the net spend of its lines, 0 in periods without it; lines
    of the unknown group are skipped.

    - Spent more than usual: the total reaches SPEND_MIN_RATIO times the median total and
      is SPEND_MIN_CENTS more, with a robust z-score of SPEND_ROBUST_Z (MAD floor
      SPEND_MAD_FLOOR of the median). Up to DRIVER_MAX groups whose own extra over their
      median is at least DRIVER_MIN_SHARE of the extra are named. For a month, the same
      month last year is named when the total is at most LAST_YEAR_SAME_RATIO times it.
    - Category spike, months only: a group reaches SPIKE_MIN_RATIO times its median, is
      at least SPIKE_MIN_CENTS and SPIKE_MIN_SHARE of the median total more, and has a
      robust z-score of SPIKE_ROBUST_Z. Groups named above are skipped, and so are groups
      at most SPIKE_LAST_YEAR_RATIO times the same month last year. A product with at
      least SPIKE_TOP_PRODUCT_SHARE of the extra is named. When one receipt accounts for at
      least SPIKE_TAG_SHARE of the extra and has tags, its first tag is named.

    :param inp: The input.
    :return: The spend finding first, if any, then the spikes; scored by the extra.
    """
    first = inp.first_purchase
    if first is None:
        return []
    period = inp.period
    history = [p for p in history_periods(period) if p.start >= first]
    if len(history) < config.MIN_HISTORY_PERIODS[period.kind]:
        return []
    end = _end(inp)
    index_of = {p.start: index for index, p in enumerate(history)}

    def slot(day: date) -> int | None:
        """Return -1 for a day in the period, the index of its history period, or None."""
        if period.start <= day <= end:
            return -1
        if day >= period.start:
            return None
        return index_of.get(period_for(period.kind, day).start)

    totals = [0] * len(history)
    total = 0
    for receipt in inp.receipts:
        index = slot(_day(receipt.purchased_at))
        if index == -1:
            total += receipt.total_cents
        elif index is not None:
            totals[index] += receipt.total_cents
    groups: dict[str, _GroupSpend] = {}
    for line in inp.lines:
        index = slot(_day(line.purchased_at))
        if index is None or line.group.kind == "unknown":
            continue
        spend = groups.setdefault(line.group.key, _GroupSpend(line.group, [0] * len(history)))
        if index >= 0:
            spend.past[index] += line.net_cents
            continue
        spend.current += line.net_cents
        spend.receipts[line.receipt_id] = spend.receipts.get(line.receipt_id, 0) + line.net_cents
        if line.webshop_id is not None:
            _, cents = spend.products.get(line.webshop_id, ("", 0))
            spend.products[line.webshop_id] = (_title(line), cents + line.net_cents)
    last_year: int | None = None
    if period.kind == "month":
        last_year = index_of.get(period_for("month", _year_before(period.start)).start)

    scored: list[Scored] = []
    usual = median(totals)
    drivers: list[tuple[float, str]] = []
    extra = total - usual
    if (
        usual > 0
        and total >= usual * config.SPEND_MIN_RATIO[period.kind]
        and extra >= config.SPEND_MIN_CENTS[period.kind]
        and extra / max(_MAD_SCALE * _mad(totals, usual), config.SPEND_MAD_FLOOR * usual)
        >= config.SPEND_ROBUST_Z
    ):
        for key, spend in groups.items():
            group_extra = spend.current - median(spend.past)
            if spend.current > 0 and group_extra >= config.DRIVER_MIN_SHARE * extra:
                drivers.append((group_extra, key))
        drivers.sort(key=lambda item: (-item[0], item[1]))
        drivers = drivers[: config.DRIVER_MAX]
        same_last_year = None
        if last_year is not None and total <= config.LAST_YEAR_SAME_RATIO * totals[last_year]:
            same_last_year = totals[last_year]
        spend_up = schemas.SpendUp(
            total_cents=total,
            usual_cents=_round(usual),
            drivers=[
                schemas.SpendDriver(group=groups[key].group, extra_cents=_round(cents))
                for cents, key in drivers
            ],
            last_year_cents=same_last_year,
        )
        scored.append((extra, spend_up))
    if period.kind != "month":
        return scored

    named = {key for _, key in drivers}
    tags_of = {receipt.id: receipt.tags for receipt in inp.receipts}
    spikes: list[tuple[float, str, schemas.Finding]] = []
    for key, spend in groups.items():
        group_usual = median(spend.past)
        rise = spend.current - group_usual
        if (
            key in named
            or spend.current < config.SPIKE_MIN_RATIO * group_usual
            or rise < max(config.SPIKE_MIN_CENTS, config.SPIKE_MIN_SHARE * usual)
        ):
            continue
        mad_floor = max(config.SPIKE_MAD_FLOOR * group_usual, config.SPIKE_MAD_FLOOR_CENTS)
        spread = max(_MAD_SCALE * _mad(spend.past, group_usual), mad_floor)
        if rise / spread < config.SPIKE_ROBUST_Z:
            continue
        if (
            last_year is not None
            and spend.current <= config.SPIKE_LAST_YEAR_RATIO * spend.past[last_year]
        ):
            continue
        top = None
        if spend.products:
            webshop_id, (title, cents) = min(
                spend.products.items(), key=lambda item: (-item[1][1], item[0])
            )
            if cents >= config.SPIKE_TOP_PRODUCT_SHARE * rise:
                top = schemas.TopProduct(webshop_id=webshop_id, title=title, cents=cents)
        tag = None
        if spend.receipts:
            receipt_id, cents = min(spend.receipts.items(), key=lambda item: (-item[1], item[0]))
            if cents >= config.SPIKE_TAG_SHARE * rise and tags_of.get(receipt_id):
                tag = tags_of[receipt_id][0]
        spike = schemas.CategorySpike(
            group=spend.group,
            current_cents=spend.current,
            usual_cents=_round(group_usual),
            top_product=top,
            tag=tag,
        )
        spikes.append((rise, key, spike))
    spikes.sort(key=lambda item: (-item[0], item[1]))
    return scored + [(rise, spike) for rise, _, spike in spikes]


# R3: price rise


@dataclass(frozen=True)
class _Point:
    """A purchase's shelf price on one basis."""

    day: date
    cents: int
    line: schemas.Line


def _shelf_price(line: schemas.Line) -> tuple[int, schemas.PriceBasis] | None:
    """Return a line's shelf price and its basis.

    :return: The price per kg or litre when known, else the shelf price per item; None
        when the line has no price.
    """
    if line.price_per_unit_cents is not None and line.price_unit is not None:
        return line.price_per_unit_cents, line.price_unit
    if line.shelf_price_cents is not None:
        return line.shelf_price_cents, "item"
    return None


def _units(line: schemas.Line, basis: schemas.PriceBasis) -> Decimal:
    """Return how many items, kilograms or litres a line bought, in basis."""
    if basis == "item":
        return Decimal(str(line.quantity))
    found = units_bought(line.quantity, line.weight_amount, line.weight_unit, line.sales_unit_size)
    return found[0] if found is not None and found[1] == basis else Decimal(0)


def _sizes_differ(before: str | None, now: str | None) -> bool:
    """Tell whether two pack sizes differ: by weight or volume when both have one, else by text."""
    old, new = parse_size(before), parse_size(now)
    if old is not None and new is not None:
        return old != new
    return before != now


def _months_between(earlier: date, later: date) -> int:
    months = (later.year - earlier.year) * _MONTHS_PER_YEAR + later.month - earlier.month
    return months - 1 if later.day < earlier.day else months


def detect_price_rises(inp: AnalyticsInput) -> list[Scored]:
    """Find products whose shelf price reached a new high for the year.

    A product is one webshop id. Its latest purchase in the period is compared with its
    purchases on the same basis (per item, kg or litre) in the PRICE_HISTORY_DAYS before the
    period. Bonus lines count, at their price before bonus. At least PRICE_MIN_POINTS
    earlier purchases on as many days are needed, the latest at most PRICE_RECENT_DAYS
    before the period. The usual price is their median over the last PRICE_BASE_DAYS, or
    of the latest PRICE_BASE_FALLBACK when none are that recent. A rise is shown when:

    - the price is at least PRICE_MIN_RATIO times the usual one and PRICE_MIN_CENTS_ITEM
      (per item) or PRICE_MIN_CENTS_UNIT (per kg or litre) more;
    - it is above every earlier purchase, so each price level is shown once;
    - no purchase within PRICE_SEASON_DAYS of the same date last year cost at least the
      price divided by PRICE_SEASON_RATIO;
    - the rise times the amount bought in the earlier purchases is at least
      PRICE_MIN_YEARLY_CENTS.

    The price is the highest in a year when the product was also bought before the
    PRICE_HISTORY_DAYS, else in the calendar months since its earliest earlier purchase.
    Pack sizes are named when the size changed for a product that is not weighed.

    :param inp: The input.
    :return: Price rises, scored by the yearly extra over the period's length.
    """
    period = inp.period
    end = _end(inp)
    earliest = period.start - timedelta(days=config.PRICE_HISTORY_DAYS)
    bought: defaultdict[int, list[tuple[date, schemas.Line]]] = defaultdict(list)
    for line in sorted(inp.lines, key=lambda line: (line.purchased_at, line.id)):
        day = _day(line.purchased_at)
        if line.webshop_id is not None and day <= end:
            bought[line.webshop_id].append((day, line))
    scored: list[tuple[float, int, schemas.Finding]] = []
    for webshop_id, purchases in bought.items():
        day, latest = purchases[-1]
        found = _shelf_price(latest)
        if day < period.start or found is None:
            continue
        now, basis = found
        points = [
            _Point(when, price[0], line)
            for when, line in purchases
            if (price := _shelf_price(line)) is not None and price[1] == basis
        ]
        earlier = [p for p in points if earliest <= p.day < period.start]
        if (
            len({p.day for p in earlier}) < config.PRICE_MIN_POINTS
            or (period.start - earlier[-1].day).days > config.PRICE_RECENT_DAYS
        ):
            continue
        base_from = period.start - timedelta(days=config.PRICE_BASE_DAYS)
        base = [p for p in earlier if p.day >= base_from] or earlier[-config.PRICE_BASE_FALLBACK :]
        usual = median([p.cents for p in base])
        min_cents = config.PRICE_MIN_CENTS_ITEM if basis == "item" else config.PRICE_MIN_CENTS_UNIT
        if now < config.PRICE_MIN_RATIO * usual or now - usual < min_cents:
            continue
        if now <= max(p.cents for p in earlier):
            continue
        last_year = day - timedelta(days=365)
        if any(
            abs((p.day - last_year).days) <= config.PRICE_SEASON_DAYS
            and p.cents * config.PRICE_SEASON_RATIO >= now
            for p in points
        ):
            continue
        yearly = Decimal(str(now - usual)) * sum(
            (_units(p.line, basis) for p in earlier), Decimal(0)
        )
        if yearly < config.PRICE_MIN_YEARLY_CENTS:
            continue
        before_size = base[-1].line.sales_unit_size
        resized = latest.weight_amount is None and _sizes_differ(
            before_size, latest.sales_unit_size
        )
        if any(p.day < earliest for p in points):
            months = _MONTHS_PER_YEAR
        else:
            months = max(1, min(_MONTHS_PER_YEAR, _months_between(earlier[0].day, day)))
        rise = schemas.PriceRise(
            webshop_id=webshop_id,
            title=_title(latest),
            unit=basis,
            before_cents=_round(usual),
            now_cents=now,
            months_high=months,
            yearly_extra_cents=_round(yearly),
            before_size=before_size if resized else None,
            now_size=latest.sales_unit_size if resized else None,
            now_pack_cents=latest.price_per_size_cents if resized else None,
        )
        scored.append((float(yearly) * _length(period) / 365, webshop_id, rise))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(score, rise) for score, _, rise in scored]


# R4, R5 and R6: habits, per product title


@dataclass
class _Product:
    """The purchases of one product title, so pack variants count as one product.

    webshop_id is the id of the latest purchase. categories holds the lowest AH category
    of each variant.
    """

    key: str
    webshop_id: int
    lines: list[tuple[date, schemas.Line]] = field(default_factory=list)
    days: list[date] = field(default_factory=list)
    categories: set[int] = field(default_factory=set)

    @property
    def latest(self) -> schemas.Line:
        return self.lines[-1][1]


def _products(inp: AnalyticsInput) -> dict[str, _Product]:
    """Group the lines up to the end of the period by normalised product title.

    Lines without a product are skipped.
    """
    end = _end(inp)
    products: dict[str, _Product] = {}
    for line in sorted(inp.lines, key=lambda line: (line.purchased_at, line.id)):
        day = _day(line.purchased_at)
        if line.webshop_id is None or day > end:
            continue
        key = " ".join(_title(line).lower().split())
        product = products.setdefault(key, _Product(key, line.webshop_id))
        product.webshop_id = line.webshop_id
        product.lines.append((day, line))
        if line.category_path:
            product.categories.add(line.category_path[-1].id)
        if not product.days or product.days[-1] != day:
            product.days.append(day)
    return products


@dataclass(frozen=True)
class _Lapse:
    """A steady staple, last bought on last, that was not bought again by due."""

    product: _Product
    last: date
    due: date
    usual_days: float


def _lapses_of(product: _Product, first_purchase: date) -> Iterator[_Lapse]:
    """Yield each time a product stopped being bought as a steady staple.

    :param product: The product.
    :param first_purchase: The scope's first purchase, to tell whether the data covers the
        same date last year.
    """
    days = product.days
    for index, last in enumerate(days):
        following = days[index + 1] if index + 1 < len(days) else None
        if following is not None and (following - last).days <= config.LAPSE_MIN_DAYS:
            continue
        if (last - days[0]).days < config.STAPLE_MIN_SPAN_DAYS:
            continue
        window = [d for d in days[: index + 1] if (last - d).days <= config.STAPLE_WINDOW_DAYS]
        if len(window) < config.STAPLE_MIN_DAYS:
            continue
        gaps = [(b - a).days for a, b in zip(window, window[1:], strict=False)]
        usual = median(gaps)
        if usual > config.STAPLE_MAX_GAP_DAYS:
            continue
        limit = max(
            config.LAPSE_GAP_MULT * usual,
            usual + config.LAPSE_MAD_K * _MAD_SCALE * _mad(gaps, usual),
            config.LAPSE_MIN_DAYS,
        )
        if limit > config.LAPSE_MAX_DAYS or max(gaps) >= limit:
            continue
        due = last + timedelta(days=floor(limit))
        if following is not None and following <= due:
            continue
        a_year_ago = due - timedelta(days=365)
        season = timedelta(days=config.SEASON_DAYS)
        if first_purchase <= a_year_ago - season and not any(
            abs(d - a_year_ago) <= season for d in days
        ):
            continue
        yield _Lapse(product, last, due, usual)


def _substitute(lapse: _Lapse, others: list[_Product]) -> _Product | None:
    """Return the product that took a lapsed staple's place.

    :param lapse: The lapse.
    :param others: The products that share a lowest AH category with the staple.
    :return: A product bought on at least SWITCH_MIN_DAYS days from SWITCH_LOOKBACK_DAYS
        before the last purchase up to the due day; among several, the one bought on the
        most days after the last purchase. None when there is none.
    """
    start = lapse.last - timedelta(days=config.SWITCH_LOOKBACK_DAYS)
    ranked: list[tuple[int, int, str, _Product]] = []
    for other in others:
        if other.key == lapse.product.key:
            continue
        days = [d for d in other.days if start <= d <= lapse.due]
        if len(days) >= config.SWITCH_MIN_DAYS:
            after = sum(1 for d in days if d > lapse.last)
            ranked.append((-after, -len(days), other.key, other))
    return min(ranked, key=lambda item: item[:3])[3] if ranked else None


def _prices(lines: list[schemas.Line], basis: schemas.PriceBasis) -> list[tuple[int, schemas.Line]]:
    """Return the shelf prices of the lines that have one on basis.

    Per item, that is the shelf price of each line that is not weighed; per kg or litre,
    the price per unit of each line priced in that unit.
    """
    found: list[tuple[int, schemas.Line]] = []
    for line in lines:
        if basis == "item":
            price = line.shelf_price_cents if line.weight_amount is None else None
        else:
            price = line.price_per_unit_cents if line.price_unit == basis else None
        if price is not None:
            found.append((price, line))
    return found


def _switch(lapse: _Lapse, target: _Product) -> tuple[float, schemas.Switched] | None:
    """Compare a lapsed staple with its substitute.

    The old product's median shelf price over its last STAPLE_WINDOW_DAYS is compared with
    the new one's from SWITCH_LOOKBACK_DAYS before the last purchase to the due day: per kg
    or litre when both have a price in that unit, per item when neither has a price per kg
    or litre. A loose item and a pack are not compared. The monthly change is the
    difference times the amount of the old product bought per 30 days.

    :return: (monthly change, finding); None when the two have no price on a shared basis.
    """
    old_from = lapse.last - timedelta(days=config.STAPLE_WINDOW_DAYS)
    new_from = lapse.last - timedelta(days=config.SWITCH_LOOKBACK_DAYS)
    old_lines = [line for day, line in lapse.product.lines if old_from <= day <= lapse.last]
    new_lines = [line for day, line in target.lines if new_from <= day <= lapse.due]
    old_units = {line.price_unit for line in old_lines if line.price_unit is not None}
    new_units = {line.price_unit for line in new_lines if line.price_unit is not None}
    basis: schemas.PriceBasis
    if not old_units and not new_units:
        basis = "item"
    elif (shared := old_lines[-1].price_unit) is not None and shared in new_units:
        basis = shared
    else:
        return None
    old, new = _prices(old_lines, basis), _prices(new_lines, basis)
    if not old or not new:
        return None
    old_cents = median([cents for cents, _ in old])
    new_cents = median([cents for cents, _ in new])
    amount = sum((_units(line, basis) for _, line in old), Decimal(0))
    monthly = Decimal(str(new_cents - old_cents)) * amount * 30 / config.STAPLE_WINDOW_DAYS
    switched = schemas.Switched(
        from_webshop_id=lapse.product.webshop_id,
        from_title=_title(lapse.product.latest),
        to_webshop_id=target.webshop_id,
        to_title=_title(target.latest),
        unit=basis,
        from_cents=_round(old_cents),
        to_cents=_round(new_cents),
        monthly_change_cents=_round(monthly),
    )
    return float(monthly), switched


def detect_lapses(inp: AnalyticsInput) -> list[Scored]:
    """Find steady staples that became overdue: switched products and lapsed staples.

    A product is one normalised title. It is a steady staple on its last purchase day when
    it was first bought at least STAPLE_MIN_SPAN_DAYS before, was bought on at least
    STAPLE_MIN_DAYS days in the STAPLE_WINDOW_DAYS up to it, and the median gap m between
    those days is at most STAPLE_MAX_GAP_DAYS. Its limit is the largest of LAPSE_GAP_MULT
    times m, m plus LAPSE_MAD_K scaled MADs of the gaps and LAPSE_MIN_DAYS; it must be at
    most LAPSE_MAX_DAYS and above every gap in the window. Without a purchase by the due
    day (the last purchase plus the whole days of the limit), the staple lapsed. A lapse
    is skipped when the data covers the same date last year and the product was not
    bought within SEASON_DAYS of it.

    A lapse with a substitute (see _substitute) in one of the lowest AH categories of the
    product's variants is a switch, shown when the monthly change is at least
    SWITCH_MIN_MONTHLY_CENTS and the substitute was not the new product of another switch
    in the SWITCH_REPEAT_DAYS before. A lapse without a substitute, or whose substitute has
    no price on a basis shared with it, is a lapsed staple. Both are found over the whole
    history, so these checks see earlier switches, and each is shown only in the period
    that holds its due day.

    :param inp: The input.
    :return: Switches, scored by the monthly change over the period's length, and lapsed
        staples, scored by their usual spend over the period's length. None for a year.
    """
    first = inp.first_purchase
    if first is None or inp.period.kind == "year":
        return []
    period = inp.period
    end = _end(inp)
    days = _length(period)
    products = _products(inp)
    by_category: defaultdict[int, list[_Product]] = defaultdict(list)
    for product in products.values():
        for category in product.categories:
            by_category[category].append(product)
    lapses = sorted(
        (lapse for product in products.values() for lapse in _lapses_of(product, first)),
        key=lambda lapse: (lapse.due, lapse.product.key),
    )
    switched_to: dict[str, date] = {}
    scored: list[tuple[float, str, schemas.Finding]] = []
    for lapse in lapses:
        if lapse.due > end:
            break
        product = lapse.product
        others = {other.key: other for c in product.categories for other in by_category[c]}
        target = _substitute(lapse, list(others.values()))
        if target is not None:
            before = switched_to.get(target.key)
            if before is not None and (lapse.due - before).days <= config.SWITCH_REPEAT_DAYS:
                continue
        found = None if target is None else _switch(lapse, target)
        finding: schemas.Finding
        if target is not None and found is not None:
            monthly, finding = found
            if abs(monthly) < config.SWITCH_MIN_MONTHLY_CENTS:
                continue
            switched_to[target.key] = lapse.due
            score = abs(monthly) * days / 30
        else:
            window_from = lapse.last - timedelta(days=config.STAPLE_WINDOW_DAYS)
            spent = sum(
                line.net_cents for d, line in product.lines if window_from <= d <= lapse.last
            )
            score = spent / config.STAPLE_WINDOW_DAYS * days
            finding = schemas.StapleLapsed(
                webshop_id=product.webshop_id,
                title=_title(product.latest),
                usual_days=_round(lapse.usual_days),
                last_bought=lapse.last,
            )
        if lapse.due >= period.start:
            scored.append((score, product.key, finding))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(score, finding) for score, _, finding in scored]


def detect_new_regulars(inp: AnalyticsInput) -> list[Scored]:
    """Find products that became regulars.

    A product is one normalised title. It is a new regular when it was bought on
    NEW_MIN_DAYS different days within NEW_WINDOW_DAYS, the last of them in the period, and
    not in the NEW_LOOKBACK_DAYS before the first of them. The scope's first purchase must
    be at least NEW_LOOKBACK_DAYS before that first day, and at least NEW_MIN_CENTS must
    have been spent on it from that day to the end of its window or the period.

    :param inp: The input.
    :return: New regulars, scored by their spend per day over the period's length. None
        for a year.
    """
    first = inp.first_purchase
    if first is None or inp.period.kind == "year":
        return []
    period = inp.period
    end = _end(inp)
    scored: list[tuple[float, str, schemas.Finding]] = []
    for product in _products(inp).values():
        days = product.days
        for index in range(len(days) - config.NEW_MIN_DAYS + 1):
            start = days[index]
            if index > 0 and (start - days[index - 1]).days <= config.NEW_LOOKBACK_DAYS:
                continue
            last = days[index + config.NEW_MIN_DAYS - 1]
            if (last - start).days >= config.NEW_WINDOW_DAYS or not period.start <= last <= end:
                continue
            if (start - first).days < config.NEW_LOOKBACK_DAYS:
                continue
            until = min(start + timedelta(days=config.NEW_WINDOW_DAYS - 1), end)
            spent = sum(line.net_cents for d, line in product.lines if start <= d <= until)
            if spent < config.NEW_MIN_CENTS:
                continue
            regular = schemas.NewRegular(
                webshop_id=product.webshop_id,
                title=_title(product.latest),
                times=sum(1 for d in days if start <= d <= until),
                weeks_window=config.NEW_WINDOW_DAYS // 7,
                spent_cents=spent,
            )
            score = spent / config.NEW_WINDOW_DAYS * _length(period)
            scored.append((score, product.key, regular))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(score, finding) for score, _, finding in scored]


DETECTORS: list[Detector] = [
    detect_spending,
    detect_price_rises,
    detect_lapses,
    detect_new_regulars,
]


def _subject(finding: schemas.Finding) -> str:
    """Return what a finding is about, to order findings with the same score."""
    if isinstance(finding, schemas.SpendUp):
        return ""
    if isinstance(finding, schemas.CategorySpike):
        return finding.group.key
    if isinstance(finding, schemas.Switched):
        return str(finding.from_webshop_id)
    return str(finding.webshop_id)


def run_detectors(inp: AnalyticsInput) -> list[schemas.Finding]:
    """Run every detector and rank the findings.

    :param inp: The input.
    :return: The "spent more than usual" finding first, then the others by score (ties by
        kind and subject); at most MAX_FINDINGS for the kind of period.
    """
    headline: list[schemas.Finding] = []
    rest: list[Scored] = []
    for detector in DETECTORS:
        for score, finding in detector(inp):
            if isinstance(finding, schemas.SpendUp):
                headline.append(finding)
            else:
                rest.append((score, finding))
    rest.sort(key=lambda item: (-item[0], item[1].kind, _subject(item[1])))
    findings = headline + [finding for _, finding in rest]
    return findings[: config.MAX_FINDINGS[inp.period.kind]]
