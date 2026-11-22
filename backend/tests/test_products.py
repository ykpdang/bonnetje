"""Tests for resolving receipt hq ids to products and categories."""

import copy
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from ah_fixtures import gql2_products, load_ah_fixture
from cryptography.fernet import Fernet
from sqlalchemy import func, select

from bonnetje.ah.client import AHClient, RateLimiter
from bonnetje.ah.formats import product_gql_1, product_gql_2
from bonnetje.ah.formats.product_gql_1 import taxonomy_path
from bonnetje.ah.parse import AHFormatError
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import (
    AhUnparsed,
    HqProduct,
    PersonalPrice,
    Product,
    ProductPrice,
    ProductTaxonomy,
    Taxonomy,
)
from bonnetje.sync.products import HqMismatchError, resolve_products

MakeUser = Callable[[str], Awaitable[UUID]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
BULK_URL = "https://api.ah.nl/mobile-services/product/search/v2/products"


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point user_session at the database as the app role."""
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
async def clean_shared_tables(owner_url: str) -> None:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "truncate hq_product, product, taxonomy, product_taxonomy, ah_unparsed cascade"
        )
    finally:
        await conn.close()


@pytest.fixture
def owner(owner_url: str) -> Callable[..., Awaitable[list[Any]]]:
    """Return a coroutine function that runs one statement as the owner and returns its rows."""
    dsn = owner_url.replace("+asyncpg", "")

    async def _run(sql: str, *args: object) -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return _run


@pytest.fixture
def client() -> AHClient:
    settings = Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


def convert_fixture() -> dict[int, int]:
    """Return hq id to webshop id from the recorded conversions."""
    mapping: dict[int, int] = {}
    for batch in load_ah_fixture("product_convert.json"):
        for index, hq_id in enumerate(batch["hq_ids"]):
            mapping[hq_id] = batch["response"]["data"][f"c{index}"]
    return mapping


class Ah:
    """Fake AH API serving the recorded conversions and product.gql.2 responses.

    Products that were converted but not recorded come back as null, like a product AH no
    longer has.
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.convert = convert_fixture()
        self.products = gql2_products()
        self.convert_requests = 0
        self.product_requests = 0
        self.queries: list[str] = []
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)
        self.bulk = router.get(BULK_URL)

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        if "productConvertId" in query:
            self.convert_requests += 1
            data = {
                f"c{alias}": self.convert.get(int(hq_id), -1)
                for alias, hq_id in re.findall(
                    r"c(\d+): productConvertId\(sourceId: (\d+)\)", query
                )
            }
        else:
            self.product_requests += 1
            self.queries.append(query)
            data = {
                f"p{alias}": copy.deepcopy(self.products.get(int(webshop_id)))
                for alias, webshop_id in re.findall(r"p(\d+): product\(id: (\d+)\)", query)
            }
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def ah() -> Any:
    with respx.mock(assert_all_called=False) as router:
        yield Ah(router)


NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def first_hq_ids(count: int) -> list[int]:
    """Return the first hq ids whose product was recorded."""
    products = gql2_products()
    return [hq for hq, webshop_id in convert_fixture().items() if webshop_id in products][:count]


async def run(client: AHClient, user: UUID, hq_ids: list[int]) -> Any:
    async with user_session(user) as session:
        return await resolve_products(session, client, user, hq_ids, NOW)


async def test_resolves_and_stores_path(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = list(convert_fixture())
    stats = await run(client, user, hq_ids)
    assert stats.fetched == len(ah.products)
    async with user_session(user) as s:
        products = (await s.execute(select(Product))).scalars().all()
        assert len(products) == len(ah.products)
        names = {t.id: (t.name, t.parent_id) for t in (await s.execute(select(Taxonomy))).scalars()}
        links = {
            link.webshop_id: link.taxonomy_id
            for link in (await s.execute(select(ProductTaxonomy))).scalars()
        }
        for product in products:
            raw = ah.products[product.webshop_id]
            if not raw["taxonomyPath"]:
                assert product.webshop_id not in links
                continue
            walked: list[str] = []
            node: int | None = links[product.webshop_id]
            while node is not None:
                walked.append(names[node][0])
                node = names[node][1]
            assert walked[::-1] == [node["name"] for node in raw["taxonomyPath"]]
            assert walked[::-1] == [
                name for _, name in taxonomy_path(raw["taxonomies"], raw["category"])
            ]
    for product in products:
        pack = ah.products[product.webshop_id]["imagePack"]
        hero = next((angle for angle in pack if angle["angle"] == "HERO"), pack[0])
        assert product.image_url == hero["large"]["url"]
    assert not ah.bulk.called


def test_taxonomy_path_cuts_second_path() -> None:
    nodes = [
        {"id": 1, "name": "Kaas"},
        {"id": 2, "name": "Geraspte kaas"},
        {"id": 3, "name": "Kaas"},
        {"id": 4, "name": "Mozzarella"},
    ]
    assert taxonomy_path(nodes, "Kaas/Geraspte kaas") == [(1, "Kaas"), (2, "Geraspte kaas")]


def test_taxonomy_path_without_category_keeps_all() -> None:
    nodes = [{"id": 1, "name": "A"}, {"id": 2, "name": "A"}]
    assert taxonomy_path(nodes, None) == [(1, "A"), (2, "A")]


async def test_failed_conversion_retried_after_7_days(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    old, recent = first_hq_ids(2)
    await owner(
        "insert into hq_product (hq_id, webshop_id, resolved_at)"
        " values ($1, null, $2), ($3, null, $4)",
        old,
        NOW - timedelta(days=8),
        recent,
        NOW - timedelta(days=1),
    )
    await run(client, user, [old, recent])
    assert ah.convert_requests == 1
    async with user_session(user) as s:
        rows = {r.hq_id: r for r in (await s.execute(select(HqProduct))).scalars()}
    assert rows[old].webshop_id == ah.convert[old]
    assert rows[old].resolved_at == NOW
    assert rows[recent].webshop_id is None
    assert rows[recent].resolved_at == NOW - timedelta(days=1)


async def test_unmatched_conversion_stored_as_null(
    client: AHClient, ah: Ah, make_user: MakeUser
) -> None:
    user = await make_user("a")
    stats = await run(client, user, [999999991])
    assert stats.converted == 1
    async with user_session(user) as s:
        row = (await s.execute(select(HqProduct))).scalar_one()
    assert (row.webshop_id, row.resolved_at) == (None, NOW)


async def test_batches_of_50(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    await run(client, user, list(range(900000000, 900000120)))
    assert ah.convert_requests == 3
    assert ah.product_requests == 0


async def test_product_raw_and_format_stored(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    await run(client, user, first_hq_ids(10))
    async with user_session(user) as s:
        products = (await s.execute(select(Product))).scalars().all()
    assert len(products) == 10
    for product in products:
        assert product.ah_format == "product.gql.2"
        assert product.parsed_with == "product.gql.2@1"
        assert product.raw == product_gql_2.strip_personal(ah.products[product.webshop_id])[0]


async def test_second_run_makes_no_requests(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    await run(client, user, first_hq_ids(10))
    converts, fetches = ah.convert_requests, ah.product_requests
    stats = await run(client, user, first_hq_ids(10))
    assert (ah.convert_requests, ah.product_requests) == (converts, fetches)
    assert (stats.converted, stats.fetched) == (0, 0)


async def test_product_refetched_after_30_days(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    await run(client, user, first_hq_ids(3))
    await owner("update product set fetched_at = $1", NOW - timedelta(days=31))
    stats = await run(client, user, first_hq_ids(3))
    assert stats.fetched == 3


async def test_null_product_keeps_mapping(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(3)
    missing = ah.convert[hq_ids[0]]
    ah.products.pop(missing)
    stats = await run(client, user, hq_ids)
    assert stats.fetched == 2
    async with user_session(user) as s:
        assert (await s.execute(select(func.count()).select_from(Product))).scalar_one() == 2
        row = await s.get(HqProduct, hq_ids[0])
    assert row is not None
    assert row.webshop_id == missing


async def test_hq_mismatch_not_linked(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    ah.products[ah.convert[hq_ids[0]]]["hqId"] = 1
    stats = await run(client, user, hq_ids)
    assert stats.hq_mismatch == 1
    async with user_session(user) as s:
        row = await s.get(HqProduct, hq_ids[0])
        assert row is not None
        assert row.webshop_id is None
        assert (await s.execute(select(func.count()).select_from(Product))).scalar_one() == 9


async def test_hq_mismatch_majority_raises(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    for hq_id in hq_ids[:5]:
        ah.products[ah.convert[hq_id]]["hqId"] = 1
    with pytest.raises(HqMismatchError):
        await run(client, user, hq_ids)


async def test_invalid_product_quarantined(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    broken = ah.convert[hq_ids[0]]
    del ah.products[broken]["title"]
    stats = await run(client, user, hq_ids)
    assert stats.quarantined == 1
    async with user_session(user) as s:
        unparsed = (await s.execute(select(AhUnparsed))).scalar_one()
        assert (unparsed.kind, unparsed.ah_id, unparsed.field_path) == (
            "product",
            str(broken),
            "title",
        )
        assert unparsed.user_id == user
        assert unparsed.ah_format == "product.gql.2"
        assert (await s.execute(select(func.count()).select_from(Product))).scalar_one() == 9


async def test_quarantine_not_repeated(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    del ah.products[ah.convert[hq_ids[0]]]["title"]
    await run(client, user, hq_ids)
    await run(client, user, hq_ids)
    async with user_session(user) as s:
        assert (await s.execute(select(func.count()).select_from(AhUnparsed))).scalar_one() == 1


async def test_many_invalid_products_raise(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    for hq_id in hq_ids[:3]:
        del ah.products[ah.convert[hq_id]]["title"]
    with pytest.raises(AHFormatError):
        await run(client, user, hq_ids)


async def test_existing_taxonomy_parent_kept(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_id = first_hq_ids(1)[0]
    nodes = ah.products[ah.convert[hq_id]]["taxonomies"]
    leaf = nodes[-1]
    await owner("insert into taxonomy (id, name, parent_id) values ($1, 'old', 42)", leaf["id"])
    await run(client, user, [hq_id])
    async with user_session(user) as s:
        node = await s.get(Taxonomy, leaf["id"])
    assert node is not None
    assert (node.name, node.parent_id) == ("old", 42)


def test_parse_warnings_for_optional_fields() -> None:
    product, warnings = product_gql_1.parse({"id": 1, "hqId": 2, "title": "x"})
    assert product.path == []
    assert warnings == [
        "brand missing",
        "category missing",
        "salesUnitSize missing",
        "taxonomies missing",
    ]


def test_parse_missing_title_has_field_path() -> None:
    with pytest.raises(AHFormatError) as caught:
        product_gql_1.parse({"id": 1, "hqId": 2})
    assert caught.value.field_path == "title"


async def test_many_invalid_products_stay_quarantined_after_raise(
    client: AHClient, ah: Ah, make_user: MakeUser
) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    for hq_id in hq_ids[:3]:
        del ah.products[ah.convert[hq_id]]["title"]
    with pytest.raises(AHFormatError):
        await run(client, user, hq_ids)
    async with user_session(user) as s:
        count = (await s.execute(select(func.count()).select_from(AhUnparsed))).scalar_one()
    assert count == 3


async def test_one_bad_of_two_does_not_raise(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(2)
    del ah.products[ah.convert[hq_ids[0]]]["title"]
    stats = await run(client, user, hq_ids)
    assert (stats.fetched, stats.quarantined) == (1, 1)


async def test_one_mismatch_of_two_does_not_raise(
    client: AHClient, ah: Ah, make_user: MakeUser
) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(2)
    ah.products[ah.convert[hq_ids[0]]]["hqId"] = 1
    stats = await run(client, user, hq_ids)
    assert (stats.fetched, stats.hq_mismatch) == (1, 1)


async def test_quarantined_product_fetched_again_after_parser_revision(
    client: AHClient, ah: Ah, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    broken = ah.convert[hq_ids[0]]
    saved = ah.products[broken].pop("title")
    await run(client, user, hq_ids)
    requests = ah.product_requests
    await run(client, user, hq_ids)
    assert ah.product_requests == requests
    monkeypatch.setattr(product_gql_2, "PARSER_REV", 2)
    ah.products[broken]["title"] = saved
    stats = await run(client, user, hq_ids)
    assert ah.product_requests == requests + 1
    assert stats.fetched == 1


async def test_quarantine_skip_is_per_user(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    a = await make_user("a")
    b = await make_user("b")
    hq_ids = first_hq_ids(10)
    del ah.products[ah.convert[hq_ids[0]]]["title"]
    await run(client, a, hq_ids)
    requests = ah.product_requests
    stats = await run(client, b, hq_ids)
    assert ah.product_requests == requests + 1
    assert stats.quarantined == 1
    async with user_session(b) as s:
        assert (await s.execute(select(func.count()).select_from(AhUnparsed))).scalar_one() == 1


async def test_mismatch_keeps_only_the_products_own_hq_id(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_a, hq_b, hq_c = first_hq_ids(3)
    webshop_id = ah.convert[hq_a]
    await owner(
        "insert into hq_product (hq_id, webshop_id, resolved_at)"
        " values ($1, $4, $5), ($2, $4, $5), ($3, $4, $5)",
        hq_a,
        hq_b,
        hq_c,
        webshop_id,
        NOW,
    )
    stats = await run(client, user, [hq_a, hq_b])
    assert stats.fetched == 1
    async with user_session(user) as s:
        rows = {r.hq_id: r.webshop_id for r in (await s.execute(select(HqProduct))).scalars()}
    assert rows == {hq_a: webshop_id, hq_b: None, hq_c: None}


async def test_warnings_are_reported(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(10)
    for hq_id in hq_ids[:3]:
        del ah.products[ah.convert[hq_id]]["brand"]
    stats = await run(client, user, hq_ids)
    assert stats.warnings == ["product.gql.2: brand missing on 3 products"]


async def _sizes(owner: Any, webshop_id: int) -> list[tuple[str, bool, datetime | None]]:
    """Return a product's size rows as (size, starts at -infinity, valid_to), oldest first."""
    rows = await owner(
        "select sales_unit_size, valid_from = '-infinity' as always, valid_to"
        " from product_size where webshop_id = $1 order by valid_from",
        webshop_id,
    )
    return [(row["sales_unit_size"], row["always"], row["valid_to"]) for row in rows]


async def _refetch(
    client: AHClient, ah: Ah, user: UUID, owner: Any, hq_id: int, size: Any, at: datetime
) -> None:
    """Let AH report another size and fetch the product again at a later time."""
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = size
    await owner("update product set fetched_at = $1", at - timedelta(days=31))
    async with user_session(user) as session:
        await resolve_products(session, client, user, [hq_id], at)


async def test_first_size_covers_all_time(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = "500 g"
    await run(client, user, [hq_id])
    assert await _sizes(owner, ah.convert[hq_id]) == [("500 g", True, None)]


async def test_same_size_keeps_one_row(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = "500 g"
    await run(client, user, [hq_id])
    await _refetch(client, ah, user, owner, hq_id, "500 g", NOW + timedelta(days=40))
    assert await _sizes(owner, ah.convert[hq_id]) == [("500 g", True, None)]


async def test_changed_size_closes_old_row(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = "500 g"
    await run(client, user, [hq_id])
    later = NOW + timedelta(days=40)
    await _refetch(client, ah, user, owner, hq_id, "450 g", later)
    webshop_id = ah.convert[hq_id]
    assert await _sizes(owner, webshop_id) == [("500 g", True, later), ("450 g", False, None)]
    [new] = await owner(
        "select valid_from from product_size where webshop_id = $1 and valid_to is null",
        webshop_id,
    )
    assert new["valid_from"] == later
    async with user_session(user) as s:
        product = await s.get(Product, webshop_id)
    assert product is not None
    assert product.sales_unit_size == "450 g"


async def test_missing_size_keeps_last_known(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = "500 g"
    await run(client, user, [hq_id])
    await _refetch(client, ah, user, owner, hq_id, None, NOW + timedelta(days=40))
    assert await _sizes(owner, ah.convert[hq_id]) == [("500 g", True, None)]


async def test_first_known_size_covers_earlier_unknown(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    ah.products[ah.convert[hq_id]]["salesUnitSize"] = None
    await run(client, user, [hq_id])
    assert await _sizes(owner, ah.convert[hq_id]) == []
    await _refetch(client, ah, user, owner, hq_id, "1 l", NOW + timedelta(days=40))
    assert await _sizes(owner, ah.convert[hq_id]) == [("1 l", True, None)]


def hq_of(ah: Ah, predicate: Callable[[dict[str, Any]], bool]) -> int:
    """Return the hq id of the first recorded product that matches."""
    return next(hq for hq, webshop in ah.convert.items() if predicate(ah.products[webshop]))


def offer_kind(raw: dict[str, Any]) -> str | None:
    return ((raw["priceV2"] or {}).get("discount") or {}).get("promotionType")


async def test_prices_and_facts_stored(client: AHClient, ah: Ah, make_user: MakeUser) -> None:
    user = await make_user("a")
    hq_id = hq_of(ah, lambda raw: offer_kind(raw) == "NATIONAL")
    await run(client, user, [hq_id])
    raw = ah.products[ah.convert[hq_id]]
    expected, _ = product_gql_2.parse(raw)
    async with user_session(user) as s:
        product = await s.get(Product, ah.convert[hq_id])
        prices = (await s.execute(select(ProductPrice))).scalars().all()
    assert product is not None
    assert (product.was_cents, product.now_cents) == (expected.was_cents, expected.now_cents)
    assert (product.unit_price_cents, product.unit_price_unit) == (
        expected.unit_price_cents,
        expected.unit_price_unit,
    )
    assert product.offer is not None and product.offer["kind"] == "NATIONAL"
    assert (product.gtin, product.nutri_score) == (expected.gtin, expected.nutri_score)
    assert (product.orderable, product.private_label) == (
        expected.orderable,
        expected.private_label,
    )
    assert product.image_url == expected.image_url
    [price] = prices
    assert (price.webshop_id, price.observed_at) == (product.webshop_id, NOW)
    assert (price.was_cents, price.now_cents, price.offer) == (
        product.was_cents,
        product.now_cents,
        product.offer,
    )


async def test_each_fetch_adds_a_price_point(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    [hq_id] = first_hq_ids(1)
    await run(client, user, [hq_id])
    later = NOW + timedelta(days=31)
    await owner("update product set fetched_at = $1", NOW - timedelta(days=1))
    ah.products[ah.convert[hq_id]]["priceV2"]["was"]["amount"] = 9.99
    async with user_session(user) as session:
        await resolve_products(session, client, user, [hq_id], later)
    rows = await owner("select observed_at, was_cents from product_price order by observed_at")
    assert [(row["observed_at"], row["was_cents"]) for row in rows][-1] == (later, 999)
    assert len(rows) == 2


async def test_personal_offer_stays_with_the_member(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    a = await make_user("a")
    b = await make_user("b")
    hq_id = hq_of(ah, lambda raw: offer_kind(raw) == "PERSONAL")
    webshop_id = ah.convert[hq_id]
    raw = ah.products[webshop_id]
    await run(client, a, [hq_id])
    [product] = await owner("select was_cents, now_cents, offer, raw from product")
    assert product["now_cents"] == product["was_cents"]
    assert product["offer"] is None
    stored_raw = json.loads(product["raw"])
    assert stored_raw["priceV2"]["discount"] is None
    assert "PERSONAL" not in json.dumps(stored_raw)
    [shared] = await owner("select now_cents, offer from product_price")
    assert (shared["now_cents"], shared["offer"]) == (product["was_cents"], None)
    async with user_session(a) as s:
        [own] = (await s.execute(select(PersonalPrice))).scalars().all()
    assert (own.user_id, own.webshop_id, own.observed_at) == (a, webshop_id, NOW)
    assert own.now_cents == round(raw["priceV2"]["now"]["amount"] * 100)
    assert own.offer is not None and own.offer["kind"] == "PERSONAL"
    assert own.raw == {"priceV2": raw["priceV2"], "price": raw["price"]}
    async with user_session(b) as s:
        assert (await s.execute(select(PersonalPrice))).scalars().all() == []


async def test_product_without_personal_offer_records_none(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_id = hq_of(ah, lambda raw: offer_kind(raw) is None and not raw["price"]["discount"])
    await run(client, user, [hq_id])
    assert await owner("select 1 from personal_price") == []


async def test_recently_bought_products_are_fetched_weekly(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    recent, old = first_hq_ids(2)
    await run(client, user, [recent, old])
    await owner("update product set fetched_at = $1", NOW - timedelta(days=8))
    async with user_session(user) as session:
        stats = await resolve_products(session, client, user, [recent, old], NOW, recent=[recent])
    assert (stats.fetched, stats.requests) == (1, 1)
    rows = await owner("select webshop_id from product where fetched_at = $1", NOW)
    assert [row["webshop_id"] for row in rows] == [ah.convert[recent]]


async def test_recent_products_not_fetched_within_a_week(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(3)
    await run(client, user, hq_ids)
    requests = ah.product_requests
    await owner("update product set fetched_at = $1", NOW - timedelta(days=6))
    async with user_session(user) as session:
        stats = await resolve_products(session, client, user, hq_ids, NOW, recent=hq_ids)
    assert (stats.fetched, stats.requests, ah.product_requests) == (0, 0, requests)


async def test_product_in_an_older_format_is_fetched_again(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_ids = first_hq_ids(2)
    await run(client, user, hq_ids)
    await owner(
        "update product set ah_format = 'product.gql.1', parsed_with = 'product.gql.1@1'"
        " where webshop_id = $1",
        ah.convert[hq_ids[0]],
    )
    stats = await run(client, user, hq_ids)
    assert stats.fetched == 1


async def test_products_are_fetched_25_per_request(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Any
) -> None:
    user = await make_user("a")
    hq_ids = list(convert_fixture())
    stats = await run(client, user, hq_ids)
    converted = len({webshop for webshop in ah.convert.values() if webshop != -1})
    assert ah.product_requests == -(-converted // 25)
    assert stats.requests == ah.convert_requests + ah.product_requests
    assert all(query.count("fragment P on Product") == 1 for query in ah.queries)
