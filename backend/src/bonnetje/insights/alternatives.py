"""Cheaper and healthier alternatives from the catalogue, and a basket at today's prices.

A product's current facts come from whichever AH saw last: the catalogue crawl or the
product's own fetch during a sync. Only regular prices are used, the same for everyone.

Alternatives are looked for among the products the scope buys regularly: bought on at least
MIN_DAYS days of the last WINDOW_DAYS. An alternative is a catalogue product in the same lowest
AH category that AH still sells in its stores. Prices are compared per kg or per litre when
the product has such a price, and then only with alternatives priced per the same unit; per
item only when neither has one. Per item, packs are compared per piece when both sizes count
pieces ("per stuk", "3 stuks"), and otherwise only when both have the same size text.
Amounts bought are scaled to a year when the scope's history in the window is shorter than
a year.

A cheaper alternative costs at least CHEAPER_MARGIN less on that basis and is ranked by what
switching saves in a year at the scope's amounts. A healthier alternative has a Nutri-Score at
least one grade better and costs at most a tolerance more; the bigger the step, the higher it
ranks, and then the cheaper. Each alternative says whether someone in the scope has bought it
before.

The alternatives of an item are split in two (see bonnetje.insights.matching): precise
matches, the same kind of product, of which at most MAX_ALTERNATIVES are shown; and the other
products of the category, of which at most MAX_OTHERS are shown and all are counted. An item
with no precise match still shows its other products. Items with a precise match come first.
Suggestions the viewer hid are left out of both. Alternatives the viewer's store does not carry
are marked and come after the others in each part, which otherwise keeps its order.
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.schemas import PriceBasis
from bonnetje.db.models import (
    CatalogueProduct,
    HiddenAlternative,
    HqProduct,
    Product,
    ProductTaxonomy,
    ReceiptLine,
    Taxonomy,
)
from bonnetje.insights.matching import Matcher, Profile, needs_similar
from bonnetje.periods import AMSTERDAM
from bonnetje.prices import units_bought
from bonnetje.sizes import parse_pieces, parse_size

WINDOW_DAYS = 365
MIN_DAYS = 3
# A history shorter than this is scaled to a year as if it were this long.
MIN_TRACKED_DAYS = 28
CHEAPER_MARGIN = 0.10
MAX_ALTERNATIVES = 3
MAX_OTHERS = 10
NUTRI_GRADES = "ABCDE"
UNITS: dict[str, Literal["kg", "l"]] = {"KG": "kg", "LT": "l"}
# The availability label of a product AH has taken out of its range.
DELISTED = "Uit het assortiment"

type Reason = Literal["unknown_product", "no_price", "no_unit_price", "size_changed"]


@dataclass(frozen=True)
class Current:
    """A product's latest known facts and regular prices.

    shelf_cents is the price of one sales unit and unit_price_cents the price per unit;
    seen_at is when AH showed them.
    """

    webshop_id: int
    hq_id: int | None
    title: str
    brand: str | None
    sales_unit_size: str | None
    image_url: str | None
    taxonomy_id: int | None
    nutri_score: str | None
    shelf_cents: int | None
    unit_price_cents: int | None
    unit: Literal["kg", "l"] | None
    seen_at: datetime

    def offered(self) -> schemas.OfferedProduct:
        """Return the product as the API shows it.

        :return: The product with its prices.
        """
        return schemas.OfferedProduct(
            webshop_id=self.webshop_id,
            title=self.title,
            brand=self.brand,
            sales_unit_size=self.sales_unit_size,
            image_url=self.image_url,
            nutri_score=self.nutri_score,
            shelf_cents=self.shelf_cents,
            unit_price_cents=self.unit_price_cents,
            unit_price_unit=self.unit,
            price_seen_at=self.seen_at,
        )


def _from_catalogue(row: CatalogueProduct) -> Current:
    return Current(
        webshop_id=row.webshop_id,
        hq_id=row.hq_id,
        title=row.title,
        brand=row.brand,
        sales_unit_size=row.sales_unit_size,
        image_url=row.image_url,
        taxonomy_id=row.taxonomy_id,
        nutri_score=row.nutri_score,
        shelf_cents=row.shelf_cents,
        unit_price_cents=row.unit_price_cents,
        unit=cast(Literal["kg", "l"] | None, row.unit_price_unit),
        seen_at=row.last_seen_at,
    )


def _has_price(current: Current) -> bool:
    return current.shelf_cents is not None or current.unit is not None


async def load_current(session: AsyncSession, webshop_ids: set[int]) -> dict[int, Current]:
    """Load the latest known facts of products from the catalogue and the fetched products.

    The source AH showed the product in last wins, unless it has no price; the category and
    the Nutri-Score fall back to the other source.

    :param session: Any session; both tables are shared.
    :param webshop_ids: The products.
    :return: The facts by webshop id; a product in neither table is left out.
    """
    if not webshop_ids:
        return {}
    ids = list(webshop_ids)
    catalogue = {
        row.webshop_id: _from_catalogue(row)
        for row in await session.scalars(
            select(CatalogueProduct).where(CatalogueProduct.webshop_id.in_(ids))
        )
    }
    rows = await session.execute(
        select(Product, ProductTaxonomy.taxonomy_id)
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == Product.webshop_id)
        .where(Product.webshop_id.in_(ids))
    )
    fetched: dict[int, Current] = {}
    for product, taxonomy_id in rows:
        unit = UNITS.get(product.unit_price_unit or "")
        fetched[product.webshop_id] = Current(
            webshop_id=product.webshop_id,
            hq_id=product.hq_id,
            title=product.title,
            brand=product.brand,
            sales_unit_size=product.sales_unit_size,
            image_url=product.image_url,
            taxonomy_id=taxonomy_id,
            nutri_score=product.nutri_score,
            shelf_cents=product.was_cents,
            unit_price_cents=product.unit_price_cents if unit else None,
            unit=unit,
            seen_at=product.fetched_at,
        )
    found: dict[int, Current] = {}
    for webshop_id in webshop_ids:
        listed, own = catalogue.get(webshop_id), fetched.get(webshop_id)
        if listed is None or own is None:
            chosen = listed or own
            if chosen is not None:
                found[webshop_id] = chosen
            continue
        newer, older = (listed, own) if listed.seen_at >= own.seen_at else (own, listed)
        if not _has_price(newer) and _has_price(older):
            newer, older = older, newer
        found[webshop_id] = replace(
            newer,
            taxonomy_id=newer.taxonomy_id or older.taxonomy_id,
            nutri_score=newer.nutri_score or older.nutri_score,
        )
    return found


@dataclass(frozen=True)
class Shelf:
    """The catalogue products of some categories.

    candidates holds, per category, the products that can be suggested: AH still sells them
    in its stores. population holds every product the last crawl found, for the word
    statistics of the matching.
    """

    candidates: dict[int, list[Current]]
    population: dict[int, list[Current]]


def _sold(row: CatalogueProduct) -> bool:
    return (
        row.hq_id is not None and row.shelf_cents is not None and row.availability_label != DELISTED
    )


async def load_shelf(session: AsyncSession, taxonomy_ids: set[int]) -> Shelf:
    """Load the catalogue products of some categories.

    :param session: Any session; the catalogue is shared.
    :param taxonomy_ids: The lowest AH categories.
    :return: The products the last crawl found; the candidates leave out those without an hq
        id (online only), those without a shelf price and those taken out of the range.
    """
    candidates: dict[int, list[Current]] = defaultdict(list)
    population: dict[int, list[Current]] = defaultdict(list)
    if not taxonomy_ids:
        return Shelf(candidates, population)
    rows = await session.scalars(
        select(CatalogueProduct).where(
            CatalogueProduct.taxonomy_id.in_(list(taxonomy_ids)),
            CatalogueProduct.gone_at.is_(None),
        )
    )
    for row in rows:
        if row.taxonomy_id is None:
            continue
        product = _from_catalogue(row)
        population[row.taxonomy_id].append(product)
        if _sold(row):
            candidates[row.taxonomy_id].append(product)
    return Shelf(candidates, population)


async def load_category_names(session: AsyncSession, taxonomy_ids: set[int]) -> dict[int, str]:
    """Load the names of some AH categories.

    :param session: Any session; the taxonomy is shared.
    :param taxonomy_ids: The categories.
    :return: The names by id.
    """
    if not taxonomy_ids:
        return {}
    rows = await session.execute(
        select(Taxonomy.id, Taxonomy.name).where(Taxonomy.id.in_(list(taxonomy_ids)))
    )
    return {taxonomy_id: name for taxonomy_id, name in rows}


type Pair = tuple[int, int]


async def load_hidden(session: AsyncSession, user_id: UUID) -> set[Pair]:
    """Load the suggestions a user hid.

    :param session: A session for the user; hidden_alternative has row-level security.
    :param user_id: The user.
    :return: The (product, alternative) webshop id pairs.
    """
    rows = await session.execute(
        select(HiddenAlternative.webshop_id, HiddenAlternative.alternative_webshop_id).where(
            HiddenAlternative.user_id == user_id
        )
    )
    return {(webshop_id, alternative) for webshop_id, alternative in rows}


@dataclass(frozen=True)
class Bought:
    """What a scope has ever bought, by webshop id and by receipt hq id."""

    webshop_ids: set[int]
    hq_ids: set[int]

    def knows(self, product: Current) -> bool:
        """Tell whether the scope has bought a product.

        :param product: The product.
        :return: True when its webshop id or its hq id is on the scope's receipts.
        """
        return product.webshop_id in self.webshop_ids or (
            product.hq_id is not None and product.hq_id in self.hq_ids
        )


async def load_bought(session: AsyncSession, user_ids: list[UUID]) -> Bought:
    """Load every product the scope has bought.

    :param session: A session for the viewer; receipt lines have row-level security.
    :param user_ids: The buyers, from resolve_scope.
    :return: The products.
    """
    rows = await session.execute(
        select(ReceiptLine.hq_id, HqProduct.webshop_id)
        .distinct()
        .outerjoin(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .where(ReceiptLine.user_id.in_(user_ids))
    )
    webshop_ids: set[int] = set()
    hq_ids: set[int] = set()
    for hq_id, webshop_id in rows:
        if hq_id is not None:
            hq_ids.add(hq_id)
        if webshop_id is not None:
            webshop_ids.add(webshop_id)
    return Bought(webshop_ids, hq_ids)


def own_price(product: Current) -> tuple[PriceBasis, int] | None:
    """Return the basis a product's price is compared on, and its price on it.

    :param product: The product.
    :return: Its price per kg or litre when it has one; else its shelf price per item. None
        without a price above 0.
    """
    if product.unit is not None:
        cents = product.unit_price_cents
        return (product.unit, cents) if cents is not None and cents > 0 else None
    cents = product.shelf_cents
    return ("item", cents) if cents is not None and cents > 0 else None


def price_on(product: Current, basis: PriceBasis) -> int | None:
    """Return a product's price on a basis, if that is its own basis.

    :param product: The product.
    :param basis: "kg", "l" or "item".
    :return: The price, or None when the product is priced on another basis.
    """
    found = own_price(product)
    return found[1] if found is not None and found[0] == basis else None


def comparable(
    mine: Current, other: Current, basis: PriceBasis, my_cents: int, other_cents: int
) -> tuple[float, float, int] | None:
    """Put two products' prices on the same footing.

    Per kg or litre the prices are as they are. Per item they are per piece when both packs
    count pieces; otherwise the products only compare when their size texts are equal.

    :param mine: The product bought.
    :param other: The alternative.
    :param basis: "kg", "l" or "item".
    :param my_cents: The price of the product bought on the basis.
    :param other_cents: The price of the alternative on the basis.
    :return: The two prices, per piece on the item basis, and the pieces in the product
        bought's pack (1 when not counted per piece); None when they do not compare.
    """
    if basis != "item":
        return my_cents, other_cents, 1
    mine_pieces, other_pieces = (
        parse_pieces(mine.sales_unit_size),
        parse_pieces(other.sales_unit_size),
    )
    if mine_pieces is not None and other_pieces is not None:
        return my_cents / mine_pieces, other_cents / other_pieces, mine_pieces
    if mine.sales_unit_size is not None and _normal(mine.sales_unit_size) == _normal(
        other.sales_unit_size
    ):
        return my_cents, other_cents, 1
    return None


def _normal(size: str | None) -> str | None:
    return None if size is None else " ".join(size.lower().split())


def regular_lines(lines: list[schemas.Line]) -> dict[int, list[schemas.Line]]:
    """Group the lines of the products bought on at least MIN_DAYS days.

    :param lines: The window's lines.
    :return: The lines by webshop id.
    """
    grouped: dict[int, list[schemas.Line]] = defaultdict(list)
    for line in lines:
        if line.webshop_id is not None:
            grouped[line.webshop_id].append(line)
    return {
        webshop_id: found
        for webshop_id, found in grouped.items()
        if len({line.purchased_at.astimezone(AMSTERDAM).date() for line in found}) >= MIN_DAYS
    }


def year_factor(lines: list[schemas.Line], today: date) -> float:
    """Return what the window's amounts are multiplied by to make them yearly.

    :param lines: The window's lines.
    :param today: The window's last day.
    :return: WINDOW_DAYS divided by the days from the first line to today, which count at
        least MIN_TRACKED_DAYS and at most WINDOW_DAYS; 1 without lines.
    """
    if not lines:
        return 1.0
    first = min(line.purchased_at.astimezone(AMSTERDAM).date() for line in lines)
    days = (today - first).days + 1
    return WINDOW_DAYS / max(MIN_TRACKED_DAYS, min(days, WINDOW_DAYS))


def yearly_amount(
    lines: list[schemas.Line], product: Current, basis: PriceBasis, factor: float
) -> float:
    """Return how much of a product the scope buys in a year, on a basis.

    Per item, weighed lines do not count. Per kg or litre, a line counts its weight, or its
    items times the pack's content; without a readable pack size, the content is the shelf
    price divided by the price per unit.

    :param lines: The product's lines in the window.
    :param product: The product's current facts.
    :param basis: "kg", "l" or "item".
    :param factor: From year_factor.
    :return: The amount in kg, litres or items.
    """
    total = 0.0
    for line in lines:
        if basis == "item":
            if line.weight_amount is None:
                total += line.quantity
            continue
        bought = units_bought(
            line.quantity, line.weight_amount, line.weight_unit, line.sales_unit_size
        )
        if bought is not None and bought[1] == basis:
            total += float(bought[0])
        elif line.weight_amount is None and product.shelf_cents and product.unit_price_cents:
            total += line.quantity * product.shelf_cents / product.unit_price_cents
    return total * factor


def _spend(amount: float, unit_cents: int) -> int:
    """Return what a yearly amount costs at the current regular price.

    It is priced like the saving is, so a saving never exceeds it. What the scope actually
    paid is lower when it bought on offer, and says nothing about what a cheaper product
    saves at regular prices.

    :param amount: From yearly_amount.
    :param unit_cents: The product's price per unit of the amount.
    :return: The cost in cents.
    """
    return round(amount * unit_cents)


@dataclass(frozen=True)
class Finder:
    """What finding alternatives needs besides the scope's products.

    names holds the category names and hidden the (product, alternative) pairs the viewer hid.
    in_store tells, per webshop id, whether the viewer's store carries a product; products
    without a known answer are left out.
    """

    shelf: Shelf
    matcher: Matcher
    bought: Bought
    hidden: set[Pair]
    names: dict[int, str]
    in_store: dict[int, bool] = field(default_factory=dict)

    def profile(self, mine: Current, taxonomy_id: int) -> Profile:
        """Return what a product needs from a precise match.

        :param mine: The product bought.
        :param taxonomy_id: Its category.
        :return: Its profile.
        """
        return self.matcher.profile(mine, taxonomy_id, self.shelf.candidates.get(taxonomy_id, []))

    def pending(self, mine: Current, taxonomy_id: int) -> bool:
        """Tell whether the precise matches of a product wait for AH's similar products.

        :param mine: The product bought.
        :param taxonomy_id: Its category.
        :return: True until the worker has read the list.
        """
        return self.matcher.pending(mine, self.profile(mine, taxonomy_id))


def _split[A: (schemas.CheaperAlternative, schemas.HealthierAlternative)](
    mine: Current, found: list[A], finder: Finder, taxonomy_id: int
) -> tuple[list[A], list[A]]:
    """Split ranked alternatives into precise matches and others, without hidden ones.

    Each alternative is marked with whether the viewer's store carries it, and those it does
    not carry move behind the rest of their part.
    """
    profile = finder.profile(mine, taxonomy_id)
    by_id = {other.webshop_id: other for other in finder.shelf.candidates.get(taxonomy_id, [])}
    precise: list[A] = []
    others: list[A] = []
    for alt in found:
        if (mine.webshop_id, alt.product.webshop_id) in finder.hidden:
            continue
        carried = finder.in_store.get(alt.product.webshop_id)
        if carried is not None:
            alt = alt.model_copy(update={"in_store": carried})
        other = by_id.get(alt.product.webshop_id)
        (precise if other is not None and profile.matches(other) else others).append(alt)
    precise.sort(key=_elsewhere)
    others.sort(key=_elsewhere)
    return precise, others


def _elsewhere(alt: schemas.CheaperAlternative | schemas.HealthierAlternative) -> bool:
    """Tell whether the viewer's store does not carry an alternative, for sorting it last."""
    return alt.in_store is False


def wanted_similar(
    regular: dict[int, list[schemas.Line]], current: dict[int, Current], finder: Finder
) -> set[int]:
    """Return the regular products whose precise matches depend on AH's similar products.

    :param regular: From regular_lines.
    :param current: The current facts of the regular products.
    :param finder: The shelf and the matcher.
    :return: Their webshop ids.
    """
    found: set[int] = set()
    for webshop_id in regular:
        mine = current.get(webshop_id)
        if mine is None or mine.taxonomy_id is None:
            continue
        if needs_similar(finder.profile(mine, mine.taxonomy_id)):
            found.add(webshop_id)
    return found


def cheaper_items(
    regular: dict[int, list[schemas.Line]],
    current: dict[int, Current],
    finder: Finder,
    factor: float,
) -> list[schemas.CheaperItem]:
    """Find cheaper alternatives for the regular products.

    :param regular: From regular_lines.
    :param current: The current facts of the regular products.
    :param finder: The candidates, the matcher, what was bought and what is hidden.
    :param factor: From year_factor.
    :return: The products with at least one alternative: those with a precise match first,
        each part best saving first.
    """
    items: list[tuple[bool, int, schemas.CheaperItem]] = []
    for webshop_id, lines in regular.items():
        mine = current.get(webshop_id)
        price = own_price(mine) if mine is not None else None
        if mine is None or price is None or mine.taxonomy_id is None:
            continue
        basis, my_cents = price
        amount = yearly_amount(lines, mine, basis, factor)
        found: list[schemas.CheaperAlternative] = []
        for other in finder.shelf.candidates.get(mine.taxonomy_id, []):
            other_cents = price_on(other, basis)
            if other.webshop_id == webshop_id or other_cents is None:
                continue
            same = comparable(mine, other, basis, my_cents, other_cents)
            if same is None:
                continue
            my_unit, other_unit, pieces = same
            if other_unit > my_unit * (1 - CHEAPER_MARGIN):
                continue
            saving = round(amount * pieces * (my_unit - other_unit))
            if saving > 0:
                found.append(
                    schemas.CheaperAlternative(
                        product=other.offered(),
                        known=finder.bought.knows(other),
                        price_cents=other_cents,
                        yearly_saving_cents=saving,
                    )
                )
        found.sort(key=lambda alt: (-alt.yearly_saving_cents, alt.product.title))
        precise, others = _split(mine, found, finder, mine.taxonomy_id)
        if not precise and not others:
            continue
        item = schemas.CheaperItem(
            product=mine.offered(),
            basis=basis,
            price_cents=my_cents,
            yearly_amount=amount,
            yearly_spend_cents=_spend(amount, my_cents),
            category=finder.names.get(mine.taxonomy_id),
            alternatives=precise[:MAX_ALTERNATIVES],
            others=others[:MAX_OTHERS],
            others_total=len(others),
            similar_pending=finder.pending(mine, mine.taxonomy_id),
        )
        best = (precise or others)[0].yearly_saving_cents
        items.append((bool(precise), best, item))
    items.sort(key=lambda entry: (not entry[0], -entry[1], entry[2].product.title))
    return [item for _, _, item in items]


def _grade(score: str | None) -> int | None:
    return NUTRI_GRADES.index(score) if score is not None and score in NUTRI_GRADES else None


def healthier_items(
    regular: dict[int, list[schemas.Line]],
    current: dict[int, Current],
    finder: Finder,
    factor: float,
    tolerance: float,
) -> list[schemas.HealthierItem]:
    """Find healthier alternatives for the regular products.

    :param regular: From regular_lines.
    :param current: The current facts of the regular products.
    :param finder: The candidates, the matcher, what was bought and what is hidden.
    :param factor: From year_factor.
    :param tolerance: How much dearer an alternative may be, as a share of the price.
    :return: The products with at least one alternative: those with a precise match first,
        each part most yearly spend first.
    """
    items: list[schemas.HealthierItem] = []
    for webshop_id, lines in regular.items():
        mine = current.get(webshop_id)
        price = own_price(mine) if mine is not None else None
        grade = _grade(mine.nutri_score) if mine is not None else None
        if mine is None or price is None or grade is None or mine.taxonomy_id is None:
            continue
        basis, my_cents = price
        found: list[schemas.HealthierAlternative] = []
        for other in finder.shelf.candidates.get(mine.taxonomy_id, []):
            other_cents = price_on(other, basis)
            other_grade = _grade(other.nutri_score)
            if other.webshop_id == webshop_id or other_cents is None or other_grade is None:
                continue
            same = comparable(mine, other, basis, my_cents, other_cents)
            if same is None or grade - other_grade < 1:
                continue
            my_unit, other_unit, _ = same
            if other_unit > my_unit * (1 + tolerance):
                continue
            found.append(
                schemas.HealthierAlternative(
                    product=other.offered(),
                    known=finder.bought.knows(other),
                    price_cents=other_cents,
                    price_change=other_unit / my_unit - 1,
                    grades_better=grade - other_grade,
                )
            )
        found.sort(key=lambda alt: (-alt.grades_better, alt.price_cents, alt.product.title))
        precise, others = _split(mine, found, finder, mine.taxonomy_id)
        if not precise and not others:
            continue
        items.append(
            schemas.HealthierItem(
                product=mine.offered(),
                basis=basis,
                price_cents=my_cents,
                yearly_spend_cents=_spend(yearly_amount(lines, mine, basis, factor), my_cents),
                category=finder.names.get(mine.taxonomy_id),
                alternatives=precise[:MAX_ALTERNATIVES],
                others=others[:MAX_OTHERS],
                others_total=len(others),
                similar_pending=finder.pending(mine, mine.taxonomy_id),
            )
        )
    items.sort(
        key=lambda item: (not item.alternatives, -item.yearly_spend_cents, item.product.title)
    )
    return items


def _same_size(then: str | None, now: str | None) -> bool:
    """Tell whether two sales unit sizes are the same pack; an unknown size counts as same."""
    if then is None or now is None:
        return True
    then_size, now_size = parse_size(then), parse_size(now)
    if then_size is not None and now_size is not None:
        return then_size == now_size
    return " ".join(then.lower().split()) == " ".join(now.lower().split())


def line_now(line: schemas.Line, product: Current) -> tuple[float, PriceBasis] | Reason:
    """Price a receipt line at a product's current regular price.

    A weighed line is priced by its weight. A counted line is priced per item, unless the
    pack size changed since it was bought; then it is priced by its content per kg or litre.

    :param line: The line.
    :param product: The product's current facts.
    :return: (cents, how it was priced), or why it cannot be priced.
    """
    if line.weight_amount is not None:
        bought = units_bought(line.quantity, line.weight_amount, line.weight_unit, None)
        if bought is None or product.unit != bought[1] or not product.unit_price_cents:
            return "no_unit_price"
        return float(bought[0]) * product.unit_price_cents, bought[1]
    if _same_size(line.sales_unit_size, product.sales_unit_size):
        if product.shelf_cents is None:
            return "no_price"
        return line.quantity * product.shelf_cents, "item"
    bought = units_bought(line.quantity, None, None, line.sales_unit_size)
    if bought is None or product.unit != bought[1] or not product.unit_price_cents:
        return "size_changed" if _has_price(product) else "no_price"
    return float(bought[0]) * product.unit_price_cents, bought[1]


def price_basket(
    lines: list[schemas.Line], current: dict[int, Current]
) -> tuple[list[schemas.BasketLine], list[schemas.UncoveredLine]]:
    """Price a period's lines, per product, at the latest known regular prices.

    A product counts as priced only when all its lines are.

    :param lines: The period's lines.
    :param current: The current facts of their products.
    :return: The priced products, most paid first, and the others, most paid first.
    """
    groups: dict[tuple[int | None, int], list[schemas.Line]] = defaultdict(list)
    for line in lines:
        key = (line.webshop_id, 0) if line.webshop_id is not None else (None, line.hq_id)
        groups[key].append(line)
    priced: list[schemas.BasketLine] = []
    uncovered: list[schemas.UncoveredLine] = []
    for (webshop_id, _), found in groups.items():
        paid = sum(line.amount_cents for line in found)
        product = current.get(webshop_id) if webshop_id is not None else None
        results: list[tuple[float, PriceBasis] | Reason] = (
            [line_now(line, product) for line in found] if product is not None else []
        )
        reason: Reason | None = (
            "unknown_product"
            if webshop_id is None
            else "no_price"
            if product is None
            else next((result for result in results if isinstance(result, str)), None)
        )
        newest = found[-1]
        if reason is not None or product is None or webshop_id is None:
            uncovered.append(
                schemas.UncoveredLine(
                    webshop_id=webshop_id,
                    hq_id=newest.hq_id,
                    title=product.title if product is not None else newest.title,
                    name=newest.name,
                    paid_cents=paid,
                    reason=reason or "no_price",
                )
            )
            continue
        amounts = [result for result in results if not isinstance(result, str)]
        bases = {basis for _, basis in amounts}
        now = round(sum(cents for cents, _ in amounts))
        weighed = [line for line in found if line.weight_amount is not None]
        weight = sum(
            float(bought[0])
            for line in weighed
            if (bought := units_bought(line.quantity, line.weight_amount, line.weight_unit, None))
        )
        priced.append(
            schemas.BasketLine(
                webshop_id=webshop_id,
                hq_id=newest.hq_id,
                title=product.title,
                image_url=product.image_url,
                quantity=sum(line.quantity for line in found if line.weight_amount is None),
                weight_kg=weight if weighed else None,
                paid_cents=paid,
                now_cents=now,
                difference_cents=now - paid,
                priced_by=bases.pop() if len(bases) == 1 else "item",
                price_seen_at=product.seen_at,
            )
        )
    priced.sort(key=lambda line: (-line.paid_cents, line.title))
    uncovered.sort(key=lambda line: (-line.paid_cents, line.title or line.name))
    return priced, uncovered
