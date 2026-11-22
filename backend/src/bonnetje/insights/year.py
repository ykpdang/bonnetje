"""The year review: a year of a scope's spending in one summary.

Products are counted by their webshop id, or by their hq id when the product is not known.
A product's times bought is the number of receipts it is on. Categories are the viewer's
top-level groups, as on the overview. A price rise compares a product's shelf price per unit
on the first and the last day it was bought in the year; it needs at least MIN_RISE_DAYS days
of purchases, MIN_RISE_SPAN_DAYS apart from first to last.
"""

from collections import defaultdict
from datetime import date
from statistics import median

from bonnetje.api import schemas
from bonnetje.insights.basis import price_point
from bonnetje.periods import AMSTERDAM

TOP = 10
MIN_RISE_DAYS = 3
MIN_RISE_SPAN_DAYS = 90


def year_totals(receipts: list[schemas.Receipt]) -> schemas.YearTotals:
    """Return the total, receipt count, average receipt and bonus of some receipts.

    :param receipts: The receipts.
    :return: The totals; the average is None without receipts.
    """
    total = sum(receipt.total_cents for receipt in receipts)
    count = len(receipts)
    return schemas.YearTotals(
        total_cents=total,
        receipt_count=count,
        average_receipt_cents=round(total / count) if count else None,
        bonus_cents=-sum(receipt.discount_total_cents for receipt in receipts),
    )


def _products(lines: list[schemas.Line]) -> list[schemas.YearProduct]:
    spent: dict[tuple[str, int], int] = defaultdict(int)
    receipts: dict[tuple[str, int], set[tuple[object, int]]] = defaultdict(set)
    titles: dict[tuple[str, int], str] = {}
    hq_ids: dict[tuple[str, int], int] = {}
    webshop_ids: dict[tuple[str, int], int | None] = {}
    for item in lines:
        key = ("w", item.webshop_id) if item.webshop_id is not None else ("h", item.hq_id)
        spent[key] += item.net_cents
        receipts[key].add((item.user_id, item.receipt_id))
        # Lines come oldest first, so the newest text wins.
        titles[key] = item.title or item.name
        hq_ids[key] = min(hq_ids.get(key, item.hq_id), item.hq_id)
        webshop_ids[key] = item.webshop_id
    return [
        schemas.YearProduct(
            webshop_id=webshop_ids[key],
            hq_id=hq_ids[key],
            title=titles[key],
            spent_cents=spent[key],
            times_bought=len(receipts[key]),
        )
        for key in spent
    ]


def _categories(lines: list[schemas.Line]) -> list[schemas.YearCategory]:
    cents: dict[str, int] = defaultdict(int)
    groups: dict[str, schemas.LineGroup] = {}
    for item in lines:
        cents[item.group.key] += item.net_cents
        groups.setdefault(item.group.key, item.group)
    found = [schemas.YearCategory(group=groups[key], cents=value) for key, value in cents.items()]
    found.sort(key=lambda category: (-category.cents, category.group.name))
    return found[:TOP]


def _price_rises(lines: list[schemas.Line]) -> list[schemas.YearPriceRise]:
    points: dict[int, dict[str, list[tuple[date, int]]]] = defaultdict(lambda: defaultdict(list))
    units: dict[tuple[int, str], schemas.PriceBasis] = {}
    titles: dict[int, str] = {}
    for item in lines:
        point = price_point(item)
        if item.webshop_id is None or point is None:
            continue
        day = item.purchased_at.astimezone(AMSTERDAM).date()
        points[item.webshop_id][point.basis].append((day, point.cents))
        units[(item.webshop_id, point.basis)] = point.unit
        titles[item.webshop_id] = item.title or item.name
    rises: list[schemas.YearPriceRise] = []
    for webshop_id, bases in points.items():
        basis = max(bases, key=lambda b: (len(bases[b]), b))
        found = bases[basis]
        days = sorted({day for day, _ in found})
        if len(days) < MIN_RISE_DAYS or (days[-1] - days[0]).days < MIN_RISE_SPAN_DAYS:
            continue
        before = round(median(cents for day, cents in found if day == days[0]))
        now = round(median(cents for day, cents in found if day == days[-1]))
        if now <= before:
            continue
        rises.append(
            schemas.YearPriceRise(
                webshop_id=webshop_id,
                title=titles[webshop_id],
                unit=units[(webshop_id, basis)],
                before_cents=before,
                now_cents=now,
                change=now / before - 1,
                first_bought=days[0],
                last_bought=days[-1],
            )
        )
    rises.sort(key=lambda rise: (-rise.change, rise.title))
    return rises[:TOP]


def year_review(
    year: int,
    lines: list[schemas.Line],
    receipts: list[schemas.Receipt],
    previous_receipts: list[schemas.Receipt],
    deposit_returned_cents: int | None,
) -> schemas.YearReview:
    """Summarise a year of spending.

    :param year: The year.
    :param lines: The year's lines, oldest first.
    :param receipts: The year's receipts.
    :param previous_receipts: The receipts of the year before.
    :param deposit_returned_cents: The deposits returned in the year, None when unknown.
    :return: The review.
    """
    totals = year_totals(receipts)
    months = [0] * 12
    weekdays = [0] * 7
    hours = [0] * 24
    for receipt in receipts:
        local = receipt.purchased_at.astimezone(AMSTERDAM)
        months[local.month - 1] += receipt.total_cents
        weekdays[local.weekday()] += 1
        hours[local.hour] += 1
    products = _products(lines)
    by_spend = sorted(products, key=lambda p: (-p.spent_cents, p.title))
    by_count = sorted(products, key=lambda p: (-p.times_bought, -p.spent_cents, p.title))
    return schemas.YearReview(
        year=year,
        total_cents=totals.total_cents,
        receipt_count=totals.receipt_count,
        average_receipt_cents=totals.average_receipt_cents,
        bonus_cents=totals.bonus_cents,
        stamps_cents=sum(receipt.stamps_cents for receipt in receipts),
        deposit_paid_cents=sum(item.deposit_cents for item in lines),
        deposit_returned_cents=deposit_returned_cents,
        months=months,
        weekdays=weekdays,
        hours=hours,
        top_by_spend=by_spend[:TOP],
        top_by_count=by_count[:TOP],
        categories=_categories(lines),
        price_rises=_price_rises(lines),
        previous=year_totals(previous_receipts) if previous_receipts else None,
    )
