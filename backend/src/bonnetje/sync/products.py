"""Resolving receipt hq ids to webshop products, their category paths and prices.

The product tables are shared by all users. Quarantined products go to the per-user
ah_unparsed table and a member's own offers to the per-user personal_price table, so
resolve_products must run inside a user session.

AH's product prices depend on the logged-in member: a Bonus Premium offer shows only to that
member. The shared tables (product, product_price) therefore get a copy of the product without
such an offer (see the format's strip_personal), and the offer itself goes to personal_price.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient
from bonnetje.ah.formats import CURRENT_PRODUCT_FORMAT, PRODUCT_FORMATS, product_parsed_with
from bonnetje.ah.parse import AHFormatError, ParsedOffer, ParsedProduct
from bonnetje.ah.queries import build_aliased_query, build_convert_query
from bonnetje.db.engine import user_session
from bonnetje.db.models import (
    AhUnparsed,
    HqProduct,
    PersonalCheck,
    PersonalPrice,
    Product,
    ProductPrice,
    ProductSize,
    ProductTaxonomy,
    Taxonomy,
)

CONVERT_BATCH = 50
PRODUCT_BATCH = 25
RETRY_UNMATCHED = timedelta(days=7)
REFETCH_PRODUCT = timedelta(days=30)
REFETCH_RECENT = timedelta(days=7)
MAX_BAD_SHARE = 0.2
MIN_BAD_TO_RAISE = 3


@dataclass(frozen=True)
class ResolveStats:
    """What resolve_products did.

    converted is the number of hq ids sent for conversion, fetched the number of products
    stored, hq_mismatch the number of products whose hqId was not the one converted from, and
    quarantined the number of products that failed validation. warnings are readable lines
    for the sync log, for example "product.gql.2: brand missing on 3 products". requests is
    the number of requests sent to AH.
    """

    converted: int
    fetched: int
    hq_mismatch: int
    quarantined: int
    warnings: list[str] = field(default_factory=list)
    requests: int = 0


@dataclass(frozen=True)
class PersonalOffer:
    """A member's own offer on a product, split off the shared product data.

    raw holds the priceV2 and price objects AH sent to the member.
    """

    webshop_id: int
    now_cents: int | None
    offer: ParsedOffer | None
    raw: dict[str, Any]


class HqMismatchError(AHFormatError):
    """Too many products of a batch have another hqId than the one they were converted from."""


def _chunks[T](items: Sequence[T], size: int) -> Iterable[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def _convert(
    session: AsyncSession, client: AHClient, hq_ids: list[int], now: datetime
) -> tuple[int, int]:
    """Convert the hq ids that need it and store the result.

    :return: How many hq ids were sent and in how many requests.
    """
    rows = (await session.execute(select(HqProduct).where(HqProduct.hq_id.in_(hq_ids)))).scalars()
    known = {row.hq_id: row for row in rows}
    cutoff = now - RETRY_UNMATCHED
    todo = [hq_id for hq_id in hq_ids if _needs_conversion(known.get(hq_id), cutoff)]
    requests = 0
    for batch in _chunks(todo, CONVERT_BATCH):
        requests += 1
        data = await client.graphql(build_convert_query(batch))
        values = [
            {
                "hq_id": hq_id,
                "webshop_id": converted_webshop_id(data[f"c{index}"]),
                "resolved_at": now,
            }
            for index, hq_id in enumerate(batch)
            if f"c{index}" in data
        ]
        if values:
            statement = insert(HqProduct).values(values)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[HqProduct.hq_id],
                    set_={
                        "webshop_id": statement.excluded.webshop_id,
                        "resolved_at": statement.excluded.resolved_at,
                    },
                )
            )
    return len(todo), requests


def _needs_conversion(row: HqProduct | None, cutoff: datetime) -> bool:
    if row is None:
        return True
    if row.webshop_id is not None:
        return False
    return row.resolved_at is None or row.resolved_at < cutoff


def converted_webshop_id(value: Any) -> int | None:
    """Return the webshop id from a productConvertId result.

    :param value: The result as AH sent it.
    :return: The webshop id, or None when AH found no product (-1) or sent something else.
    """
    if isinstance(value, int) and not isinstance(value, bool) and value != -1:
        return value
    return None


def is_fresh(
    fetched_at: datetime,
    ah_format: str | None,
    recent: bool,
    now: datetime,
    *,
    interval: timedelta | None = None,
) -> bool:
    """Tell whether a stored product needs no fetch yet.

    A product bought recently is fetched again after REFETCH_RECENT, others after
    REFETCH_PRODUCT, unless an interval is given. A product stored in an older format is
    fetched again at once.

    :param fetched_at: When the product was last fetched.
    :param ah_format: The format it was stored in.
    :param recent: Whether the user bought it recently.
    :param now: The current time.
    :param interval: The time after which the product is fetched again, in place of
        REFETCH_RECENT and REFETCH_PRODUCT.
    :return: True when it needs no fetch.
    """
    if ah_format != CURRENT_PRODUCT_FORMAT:
        return False
    if interval is None:
        interval = REFETCH_RECENT if recent else REFETCH_PRODUCT
    return fetched_at >= now - interval


async def _needs_fetch(
    session: AsyncSession,
    user_id: UUID,
    hq_ids: list[int],
    recent: set[int],
    now: datetime,
    interval: timedelta | None,
    forced: set[int],
) -> dict[int, set[int]]:
    """Return the webshop ids to fetch, each with the hq ids that were converted to it.

    Products in forced are fetched whatever their age.
    """
    rows = await session.execute(
        select(HqProduct.hq_id, HqProduct.webshop_id).where(
            HqProduct.hq_id.in_(hq_ids), HqProduct.webshop_id.is_not(None)
        )
    )
    sources: dict[int, set[int]] = {}
    for hq_id, webshop_id in rows:
        if webshop_id is None:
            continue
        sources.setdefault(webshop_id, set()).add(hq_id)
    stored = await session.execute(
        select(Product.webshop_id, Product.fetched_at, Product.ah_format).where(
            Product.webshop_id.in_(list(sources))
        )
    )
    for webshop_id, fetched_at, ah_format in stored:
        if webshop_id not in forced and is_fresh(
            fetched_at, ah_format, bool(sources[webshop_id] & recent), now, interval=interval
        ):
            del sources[webshop_id]
    # A product this user has set aside is not fetched again until the parser revision
    # changes, because the same response would fail the same way.
    quarantined = await session.execute(
        select(AhUnparsed.ah_id).where(
            AhUnparsed.user_id == user_id,
            AhUnparsed.kind == "product",
            AhUnparsed.resolved_at.is_(None),
            AhUnparsed.ah_format == CURRENT_PRODUCT_FORMAT,
            AhUnparsed.parsed_with == product_parsed_with(CURRENT_PRODUCT_FORMAT),
        )
    )
    for (ah_id,) in quarantined:
        if ah_id.isdigit():
            sources.pop(int(ah_id), None)
    return sources


async def _quarantine(user_id: UUID, failures: list[tuple[int, Any, AHFormatError]]) -> None:
    """Store failed products in ah_unparsed, in a transaction of their own.

    The transaction commits at once, so the rows stay when resolve_products raises and the
    caller rolls back its own transaction. An open row of the same product is replaced, so
    each product has at most one open row.
    """
    if not failures:
        return
    async with user_session(user_id) as session:
        for webshop_id, raw, error in failures:
            ah_id = str(webshop_id)
            await session.execute(
                delete(AhUnparsed).where(
                    AhUnparsed.user_id == user_id,
                    AhUnparsed.kind == "product",
                    AhUnparsed.ah_id == ah_id,
                    AhUnparsed.resolved_at.is_(None),
                )
            )
            session.add(
                AhUnparsed(
                    user_id=user_id,
                    kind="product",
                    ah_id=ah_id,
                    ah_format=CURRENT_PRODUCT_FORMAT,
                    parsed_with=product_parsed_with(CURRENT_PRODUCT_FORMAT),
                    raw=raw if isinstance(raw, dict) else {"value": raw},
                    error=error.message,
                    field_path=error.field_path,
                )
            )


def product_query(fmt: str, webshop_ids: Sequence[int]) -> str:
    """Build the query that fetches products in a format version.

    A format module may define FRAGMENTS, GraphQL fragments that its FIELDS use; they are
    added once after the aliased fields, which keeps a query for many products short.

    :param fmt: A product format id.
    :param webshop_ids: The products to fetch; the results are aliased p0..pN.
    :return: The query text.
    """
    module = PRODUCT_FORMATS[fmt]
    query = build_aliased_query(f"product(id: {{id}}) {{ {module.FIELDS} }}", webshop_ids, "p")
    fragments = getattr(module, "FRAGMENTS", "")
    return f"{query} {fragments}" if fragments else query


def parse_product_checked(fmt: str, raw: Any, webshop_id: int) -> tuple[ParsedProduct, list[str]]:
    """Parse a product with a format version and check it is the requested one.

    :param fmt: A product format id.
    :param raw: The product object as AH sent it.
    :param webshop_id: The webshop id it was requested or stored under.
    :return: The product and warnings about optional fields.
    :raises KeyError: If the format id is unknown.
    :raises AHFormatError: If the product does not match the format or has another id.
    """
    if not isinstance(raw, dict):
        raise AHFormatError(fmt, "", "product is not an object")
    product, warnings = PRODUCT_FORMATS[fmt].parse(raw)
    if product.webshop_id != webshop_id:
        raise AHFormatError(fmt, "id", "id differs from the requested id")
    return product, warnings


def _too_many(count: int, batch_size: int) -> bool:
    return count >= MIN_BAD_TO_RAISE and count > MAX_BAD_SHARE * batch_size


def _warning_lines(counts: Counter[str], quarantined: int, mismatched: int) -> list[str]:
    fmt = CURRENT_PRODUCT_FORMAT
    lines = [f"{fmt}: {text} on {n} products" for text, n in sorted(counts.items())]
    if quarantined:
        lines.append(f"{fmt}: {quarantined} products failed validation and were set aside")
    if mismatched:
        lines.append(f"{fmt}: {mismatched} products have another hqId and were not linked")
    return lines


def offer_json(offer: ParsedOffer | None) -> dict[str, Any] | None:
    """Return the JSON summary stored for an offer.

    :param offer: The offer, or None.
    :return: The offer's fields by name, or None.
    """
    return None if offer is None else asdict(offer)


def product_values(fmt: str, parsed: ParsedProduct) -> dict[str, Any]:
    """Return the product columns built from a parsed product.

    These are the columns a rebuild sets again; the hq id, image, raw response, format and
    fetch time are set by the caller.

    :param fmt: The product format id the product was parsed with.
    :param parsed: The parsed product, from the shared copy of the response.
    :return: Column values, including parsed_with.
    """
    return {
        "title": parsed.title,
        "brand": parsed.brand,
        "sales_unit_size": parsed.sales_unit_size,
        "was_cents": parsed.was_cents,
        "now_cents": parsed.now_cents,
        "unit_price_cents": parsed.unit_price_cents,
        "unit_price_unit": parsed.unit_price_unit,
        "offer": offer_json(parsed.offer),
        "gtin": parsed.gtin,
        "nutri_score": parsed.nutri_score,
        "orderable": parsed.orderable,
        "availability_label": parsed.availability_label,
        "private_label": parsed.private_label,
        "parsed_with": product_parsed_with(fmt),
    }


def has_prices(parsed: ParsedProduct) -> bool:
    """Tell whether a parsed product carries any price, which formats before gql.2 do not."""
    return any(
        value is not None for value in (parsed.was_cents, parsed.now_cents, parsed.unit_price_cents)
    )


async def record_prices(
    session: AsyncSession, products: list[ParsedProduct], observed_at: datetime
) -> None:
    """Record the shared prices of products as seen at one fetch.

    A product without prices is skipped. A row for the same product and time is replaced, so
    parsing a stored response again corrects the prices of that fetch.

    :param session: Any session; product_price is shared.
    :param products: The parsed products, from the shared copies of the responses.
    :param observed_at: When the products were fetched.
    """
    rows = [
        {
            "webshop_id": parsed.webshop_id,
            "observed_at": observed_at,
            "was_cents": parsed.was_cents,
            "now_cents": parsed.now_cents,
            "unit_price_cents": parsed.unit_price_cents,
            "unit_price_unit": parsed.unit_price_unit,
            "offer": offer_json(parsed.offer),
        }
        for parsed in products
        if has_prices(parsed)
    ]
    if not rows:
        return
    statement = insert(ProductPrice).values(rows)
    excluded = statement.excluded
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[ProductPrice.webshop_id, ProductPrice.observed_at],
            set_={
                name: getattr(excluded, name)
                for name in ("was_cents", "now_cents", "unit_price_cents", "unit_price_unit")
            }
            | {"offer": excluded.offer},
        )
    )


async def record_personal_prices(
    session: AsyncSession,
    user_id: UUID,
    offers: list[PersonalOffer],
    observed_at: datetime,
    without_offer: Iterable[int] = (),
) -> None:
    """Record a member's own offers as seen at one fetch.

    A product fetched without an own offer whose newest row still holds one gets a row
    without an offer, so an offer that ended stops counting at once.

    :param session: A session of user_id; personal_price has row-level security.
    :param user_id: The member the offers were shown to.
    :param offers: The offers split off the fetched products.
    :param observed_at: When the products were fetched.
    :param without_offer: The webshop ids of products fetched with no own offer.
    """
    rows: list[dict[str, Any]] = [
        {
            "user_id": user_id,
            "webshop_id": offer.webshop_id,
            "observed_at": observed_at,
            "now_cents": offer.now_cents,
            "offer": offer_json(offer.offer),
            "raw": offer.raw,
        }
        for offer in offers
    ]
    ended = await _ended_offers(session, user_id, list(without_offer))
    rows.extend(
        {
            "user_id": user_id,
            "webshop_id": webshop_id,
            "observed_at": observed_at,
            "now_cents": None,
            "offer": None,
            "raw": None,
        }
        for webshop_id in ended
    )
    if rows:
        await session.execute(insert(PersonalPrice).values(rows).on_conflict_do_nothing())


async def _ended_offers(session: AsyncSession, user_id: UUID, webshop_ids: list[int]) -> list[int]:
    """Return those products whose newest personal_price row of the user holds an offer."""
    if not webshop_ids:
        return []
    newest = (
        select(PersonalPrice.webshop_id, PersonalPrice.offer)
        .where(PersonalPrice.user_id == user_id, PersonalPrice.webshop_id.in_(webshop_ids))
        .order_by(PersonalPrice.webshop_id, PersonalPrice.observed_at.desc())
        .ext(distinct_on(PersonalPrice.webshop_id))
    )
    return [webshop_id for webshop_id, offer in await session.execute(newest) if offer is not None]


async def record_personal_checks(
    session: AsyncSession, user_id: UUID, webshop_ids: Iterable[int], checked_at: datetime
) -> None:
    """Record that the user fetched products, whether or not AH returned them.

    :param session: A session of user_id; personal_check has row-level security.
    :param user_id: The user whose account fetched the products.
    :param webshop_ids: The products asked for; those not stored in product are left out.
    :param checked_at: When they were fetched.
    """
    wanted = sorted(set(webshop_ids))
    if not wanted:
        return
    ids = list(
        await session.scalars(select(Product.webshop_id).where(Product.webshop_id.in_(wanted)))
    )
    if not ids:
        return
    statement = insert(PersonalCheck).values(
        [{"user_id": user_id, "webshop_id": i, "checked_at": checked_at} for i in ids]
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[PersonalCheck.user_id, PersonalCheck.webshop_id],
            set_={"checked_at": statement.excluded.checked_at},
        )
    )


def split_personal(
    fmt: str, raw: dict[str, Any], parsed: ParsedProduct
) -> tuple[ParsedProduct, dict[str, Any], PersonalOffer | None]:
    """Split a member's own offer off a parsed product.

    A format with prices defines strip_personal, which makes the shared copy, and
    personal_offer, which reads the member's own price and offer.

    :param fmt: The product format id.
    :param raw: The product object as AH sent it to the member.
    :param parsed: raw, parsed.
    :return: The shared product parsed again from the shared copy, that copy, and the offer;
        the product and raw unchanged with None when there is no own offer or the format
        has no prices.
    :raises AHFormatError: If the shared copy does not parse, which cannot happen for a
        response that parsed whole.
    """
    module = PRODUCT_FORMATS[fmt]
    strip = getattr(module, "strip_personal", None)
    if strip is None:
        return parsed, raw, None
    shared, removed = strip(raw)
    if removed is None:
        return parsed, raw, None
    shared_parsed, _ = module.parse(shared)
    own = module.personal_offer(raw)
    now_cents, offer = own if own is not None else (None, None)
    return shared_parsed, shared, PersonalOffer(parsed.webshop_id, now_cents, offer, removed)


async def store_products(
    session: AsyncSession,
    fmt: str,
    products: list[tuple[ParsedProduct, dict[str, Any]]],
    now: datetime,
) -> None:
    """Insert or update products with their category paths, prices and size history.

    A product's hq id is taken from any other product row that still holds it. A product
    without an image keeps the stored one. Sizes are recorded with record_sizes and prices
    with record_prices.

    :param session: Any session; the product tables are shared.
    :param fmt: The product format id the products were parsed with.
    :param products: Each parsed product with the shared copy of the object AH sent.
    :param now: Stored as fetched_at, the time of the price record, and the time a changed
        size starts.
    """
    if not products:
        return
    webshop_ids = [parsed.webshop_id for parsed, _ in products]
    # product.hq_id is unique; a stale row of another product may still hold it.
    await session.execute(
        update(Product)
        .where(
            Product.hq_id.in_([parsed.hq_id for parsed, _ in products]),
            Product.webshop_id.not_in(webshop_ids),
        )
        .values(hq_id=None)
    )
    rows = [
        {
            "webshop_id": parsed.webshop_id,
            "hq_id": parsed.hq_id,
            "image_url": parsed.image_url,
            "fetched_at": now,
            "raw": raw,
            "ah_format": fmt,
            **product_values(fmt, parsed),
        }
        for parsed, raw in sorted(products, key=lambda item: item[0].webshop_id)
    ]
    statement = insert(Product).values(rows)
    excluded = statement.excluded
    replaced = [name for name in rows[0] if name not in ("webshop_id", "image_url")]
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[Product.webshop_id],
            set_={name: getattr(excluded, name) for name in replaced}
            | {"image_url": func.coalesce(excluded.image_url, Product.image_url)},
        )
    )
    await record_sizes(
        session, {parsed.webshop_id: parsed.sales_unit_size for parsed, _ in products}, now
    )
    await store_paths(session, [parsed for parsed, _ in products])
    await record_prices(session, [parsed for parsed, _ in products], now)


async def record_sizes(session: AsyncSession, sizes: dict[int, str | None], at: datetime) -> None:
    """Record products' current sizes in their size history.

    A product without a history gets one row from -infinity, so its earlier purchases get
    the first size known. A size that differs from the open row closes that row at at and
    opens a new one from at. A size reported at or before the open row's start replaces the
    open row's size instead. A missing size changes nothing.

    Call it after the product rows are written in the same transaction: their row locks keep
    two syncs from recording the same product at once.

    :param session: Any session; product_size is shared.
    :param sizes: Each product's size as AH reports it now, by webshop id.
    :param at: When the sizes were fetched.
    """
    known = {webshop_id: size for webshop_id, size in sizes.items() if size}
    if not known:
        return
    rows = await session.execute(
        select(
            ProductSize.webshop_id,
            ProductSize.sales_unit_size,
            (ProductSize.valid_from >= at).label("not_before"),
        ).where(ProductSize.webshop_id.in_(list(known)), ProductSize.valid_to.is_(None))
    )
    open_rows = {webshop_id: (size, not_before) for webshop_id, size, not_before in rows}
    first: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for webshop_id, size in known.items():
        current = open_rows.get(webshop_id)
        if current is None:
            first.append({"webshop_id": webshop_id, "sales_unit_size": size})
        elif current[0] == size:
            continue
        elif current[1]:
            await session.execute(
                update(ProductSize)
                .where(ProductSize.webshop_id == webshop_id, ProductSize.valid_to.is_(None))
                .values(sales_unit_size=size)
            )
        else:
            changed.append({"webshop_id": webshop_id, "sales_unit_size": size, "valid_from": at})
    await _insert_first_sizes(session, first)
    if changed:
        await session.execute(
            update(ProductSize)
            .where(
                ProductSize.webshop_id.in_([row["webshop_id"] for row in changed]),
                ProductSize.valid_to.is_(None),
            )
            .values(valid_to=at)
        )
        await session.execute(insert(ProductSize).values(changed))


async def correct_open_size(session: AsyncSession, webshop_id: int, size: str | None) -> None:
    """Set the size of a product's open size row, for a product parsed again.

    Parsing the stored response again reads the size AH reported at the last fetch, so it
    replaces the open row's size rather than starting a new one. A product without a
    history gets one row from -infinity. A missing size changes nothing.

    :param session: Any session; product_size is shared.
    :param webshop_id: The product.
    :param size: The size the stored response gives now.
    """
    if not size:
        return
    corrected = await session.execute(
        update(ProductSize)
        .where(ProductSize.webshop_id == webshop_id, ProductSize.valid_to.is_(None))
        .values(sales_unit_size=size)
        .returning(ProductSize.webshop_id)
    )
    if corrected.first() is None:
        await _insert_first_sizes(session, [{"webshop_id": webshop_id, "sales_unit_size": size}])


async def _insert_first_sizes(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Insert size rows from -infinity for products without a history."""
    if not rows:
        return
    always = literal("-infinity").cast(ProductSize.valid_from.type)
    statement = insert(ProductSize).values([{**row, "valid_from": always} for row in rows])
    await session.execute(statement.on_conflict_do_nothing())


async def insert_taxonomy_nodes(session: AsyncSession, paths: list[list[tuple[int, str]]]) -> None:
    """Insert the nodes of category paths that are not stored yet.

    A stored node keeps its name and parent.

    :param session: Any session; the taxonomy is shared.
    :param paths: Category paths, top level first, as (taxonomy id, name) pairs.
    """
    nodes: dict[int, dict[str, Any]] = {}
    for path in paths:
        parent: int | None = None
        for node_id, name in path:
            nodes.setdefault(node_id, {"id": node_id, "name": name, "parent_id": parent})
            parent = node_id
    if nodes:
        await session.execute(
            insert(Taxonomy).values(list(nodes.values())).on_conflict_do_nothing()
        )


async def store_paths(session: AsyncSession, products: list[ParsedProduct]) -> None:
    """Store the category paths of products.

    New taxonomy nodes are inserted; a stored node keeps its name and parent. A product
    without a path keeps its stored category.

    :param session: Any session; the taxonomy tables are shared.
    :param products: The parsed products.
    """
    await insert_taxonomy_nodes(session, [parsed.path for parsed in products])
    leaves = [
        {"webshop_id": parsed.webshop_id, "taxonomy_id": parsed.path[-1][0]}
        for parsed in products
        if parsed.path
    ]
    if leaves:
        statement = insert(ProductTaxonomy).values(leaves)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[ProductTaxonomy.webshop_id],
                set_={"taxonomy_id": statement.excluded.taxonomy_id},
            )
        )


async def unlink_other_hq_ids(session: AsyncSession, parsed: ParsedProduct) -> None:
    """Unlink every hq id converted to a product except the one the product itself reports.

    :param session: Any session; hq_product is shared.
    :param parsed: The parsed product.
    """
    await session.execute(
        update(HqProduct)
        .where(HqProduct.webshop_id == parsed.webshop_id, HqProduct.hq_id != parsed.hq_id)
        .values(webshop_id=None)
    )


async def resolve_products(
    session: AsyncSession,
    client: AHClient,
    user_id: UUID,
    hq_ids: Iterable[int],
    now: datetime,
    *,
    recent: Iterable[int] = (),
    refetch_after: timedelta | None = None,
    forced: Iterable[int] = (),
) -> ResolveStats:
    """Make sure every hq id has its webshop id, fresh product data, prices and category path.

    Run this inside a user session for user_id, and use that account's token for the client.
    Hq ids that are already resolved and fresh (see is_fresh) cost no requests. Products are
    fetched PRODUCT_BATCH per request. Each fetch records the shared prices in product_price
    and the member's own offers in personal_price; personal_check records that the member
    fetched the products.

    :param session: A session of the syncing user.
    :param client: A client with the syncing account's token.
    :param user_id: The syncing user, who owns quarantined products and own offers.
    :param hq_ids: The hq ids found on receipt lines.
    :param now: The current time.
    :param recent: The hq ids among hq_ids that the user bought recently; their products are
        fetched again after REFETCH_RECENT instead of REFETCH_PRODUCT.
    :param refetch_after: The time after which every product of hq_ids is fetched again, in
        place of REFETCH_RECENT and REFETCH_PRODUCT.
    :param forced: Webshop ids fetched whatever their age, unless quarantined.
    :return: What was converted, fetched and set aside, and how many requests it took.
    :raises HqMismatchError: If at least 3 and more than 20% of a product batch has another
        hqId than the one it was converted from.
    :raises AHFormatError: If at least 3 and more than 20% of a product batch fails
        validation. Failed products are stored in ah_unparsed first, in a separate committed
        transaction, so they stay when the caller rolls back its own transaction.
    """
    fmt = CURRENT_PRODUCT_FORMAT
    ids = sorted(set(hq_ids))
    if not ids:
        return ResolveStats(0, 0, 0, 0)
    converted, requests = await _convert(session, client, ids, now)
    sources = await _needs_fetch(
        session, user_id, ids, set(recent), now, refetch_after, set(forced)
    )
    accepted: list[tuple[ParsedProduct, dict[str, Any]]] = []
    offers: list[PersonalOffer] = []
    warning_counts: Counter[str] = Counter()
    mismatched = quarantined = 0
    for batch in _chunks(sorted(sources), PRODUCT_BATCH):
        data = await client.graphql(product_query(fmt, batch))
        requests += 1
        failures: list[tuple[int, Any, AHFormatError]] = []
        wrong_hq: list[ParsedProduct] = []
        good: list[tuple[ParsedProduct, dict[str, Any]]] = []
        for index, webshop_id in enumerate(batch):
            raw = data.get(f"p{index}")
            if raw is None:
                continue
            try:
                parsed, warnings = parse_product_checked(fmt, raw, webshop_id)
                shared, shared_raw, offer = split_personal(fmt, raw, parsed)
            except AHFormatError as error:
                failures.append((webshop_id, raw, error))
                continue
            warning_counts.update(warnings)
            if parsed.hq_id in sources[webshop_id]:
                good.append((shared, shared_raw))
                if offer is not None:
                    offers.append(offer)
            else:
                wrong_hq.append(parsed)
        await _quarantine(user_id, failures)
        if _too_many(len(failures), len(batch)):
            first = failures[0][2]
            raise AHFormatError(
                fmt,
                first.field_path,
                f"{len(failures)} of {len(batch)} products failed validation: {first.message}",
            )
        if _too_many(len(wrong_hq), len(batch)):
            raise HqMismatchError(
                fmt,
                "hqId",
                f"{len(wrong_hq)} of {len(batch)} products have another hqId than converted from",
            )
        for parsed in [product for product, _ in good] + wrong_hq:
            await unlink_other_hq_ids(session, parsed)
        quarantined += len(failures)
        mismatched += len(wrong_hq)
        accepted.extend(good)
    await store_products(session, fmt, accepted, now)
    with_offer = {offer.webshop_id for offer in offers}
    await record_personal_prices(
        session,
        user_id,
        offers,
        now,
        [parsed.webshop_id for parsed, _ in accepted if parsed.webshop_id not in with_offer],
    )
    await record_personal_checks(session, user_id, sources, now)
    return ResolveStats(
        converted,
        len(accepted),
        mismatched,
        quarantined,
        _warning_lines(warning_counts, quarantined, mismatched),
        requests,
    )
