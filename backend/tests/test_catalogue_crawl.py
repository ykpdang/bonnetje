"""Crawling AH's range into the shared catalogue, a slice at a time."""

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from cryptography.fernet import Fernet
from pydantic import ValidationError

from bonnetje import cli
from bonnetje.ah import catalogue as ah_catalogue
from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHClient, RateLimiter, TokenSet
from bonnetje.config import Settings, get_settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import _sessionmaker
from bonnetje.sync import catalogue
from bonnetje.sync.catalogue import (
    SliceResult,
    crawl_slice,
    run_daily_slice,
    run_slice,
)
from bonnetje.sync.lock import named_lock
from bonnetje.sync.tokens import link_account

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
ANONYMOUS_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/anonymous"
NOW = datetime(2026, 11, 22, 8, tzinfo=UTC)
QUERY = re.compile(r"taxonomyId: (\d+), size: (\d+), page: (\d+)")


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    monkeypatch.setenv("BONNETJE_AH_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture
def owner(owner_url: str) -> Owner:
    dsn = owner_url.replace("+asyncpg", "")

    async def _run(sql: str, *args: object) -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return _run


@pytest.fixture(autouse=True)
async def clean(owner: Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    await owner(
        "truncate catalogue_crawl, catalogue_product, taxonomy, ah_anonymous_session cascade"
    )
    monkeypatch.setattr(ah_catalogue, "PAGE_SIZE", 2)
    monkeypatch.setattr(catalogue, "TOP_CATEGORIES", (100, 200))


def _product(webshop_id: int, path: list[tuple[int, str]], **fields: Any) -> dict[str, Any]:
    product = {
        "id": webshop_id,
        "hqId": webshop_id + 1000,
        "title": f"Product {webshop_id}",
        "brand": "AH",
        "salesUnitSize": "500 g",
        "isDeactivated": False,
        "icons": ["NUTRISCORE_C"],
        "taxonomyPath": [{"id": node, "name": name} for node, name in path],
        "priceV2": {
            "was": {"amount": 1.0},
            "unitInfo": {"description": "KG", "price": {"amount": 2.0}},
        },
        "price": None,
        "availability": {"isOrderable": True, "availabilityLabel": None},
        "imagePack": [],
    }
    product.update(fields)
    return product


DAIRY = [(100, "Zuivel"), (101, "Melk")]
BREAD = [(200, "Bakkerij"), (201, "Brood")]


class FakeAH:
    """Answers productSearch pages from a table of products per top category."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.products: dict[int, list[dict[str, Any]]] = {}
        self.totals: dict[int, int] = {}
        self.asked: list[tuple[int, int]] = []
        # The (category, search, page) of each page asked for with a search text.
        self.searched: list[tuple[int, str, int]] = []
        # (category, page) pairs AH refuses with a GraphQL error at any page size or only
        # at the asked page, and the product offsets of a category it refuses at any size.
        self.fail: set[tuple[int, int]] = set()
        self.http_fail: set[tuple[int, int]] = set()
        self.bad_offsets: dict[int, set[int]] = {}
        # The child categories AH lists for a category.
        self.children: dict[int, list[int]] = {}
        self.status = 200
        self.tokens: list[str | None] = []
        self.refresh_status = 200
        self.refreshes = 0
        # How many of the next GraphQL requests to answer with HTTP 401.
        self.rejections = 0
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)
        router.post(REFRESH_URL).mock(side_effect=self._refresh)
        router.post(ANONYMOUS_URL).mock(side_effect=self._anonymous)
        # The bodies of the anonymous token requests, and the status AH answers them with.
        self.anonymous: list[dict[str, Any]] = []
        self.anonymous_status = 200

    def _anonymous(self, request: httpx.Request) -> httpx.Response:
        self.anonymous.append(json.loads(request.content))
        if self.anonymous_status != 200:
            return httpx.Response(self.anonymous_status, json={})
        number = len(self.anonymous)
        return httpx.Response(
            200,
            json={
                "access_token": f"AN{number}",
                "refresh_token": f"RN{number}",
                "expires_in": 604798,
            },
        )

    def _refresh(self, request: httpx.Request) -> httpx.Response:
        self.refreshes += 1
        if self.refresh_status != 200:
            return httpx.Response(self.refresh_status, json={})
        return httpx.Response(
            200, json={"access_token": "A2", "refresh_token": "R2", "expires_in": 604798}
        )

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        self.tokens.append(request.headers.get("Authorization"))
        if self.rejections:
            self.rejections -= 1
            return httpx.Response(401, json={})
        if self.status != 200:
            return httpx.Response(self.status, json={})
        body = json.loads(request.content)
        query = body["query"]
        match = QUERY.search(query)
        assert match is not None
        taxonomy_id, size, page = (int(group) for group in match.groups())
        if "children }" in query:
            nodes = (
                [{"id": taxonomy_id, "children": self.children[taxonomy_id]}]
                if taxonomy_id in self.children
                else []
            )
            result = {"products": [{"taxonomies": nodes}]}
            return httpx.Response(200, json={"data": {"s": result}})
        search = (body.get("variables") or {}).get("q")
        if search is not None:
            self.searched.append((taxonomy_id, search, page))
            words = search.lower().split()
            found = [
                product
                for product in self.products.get(taxonomy_id, [])
                if all(
                    word in f"{product['brand']} {product['title']}".lower().split()
                    for word in words
                )
            ]
            result = {
                "page": {"totalElements": len(found), "totalPages": -(-len(found) // size)},
                "products": found[page * size : (page + 1) * size],
            }
            return httpx.Response(200, json={"data": {"s": result}})
        self.asked.append((taxonomy_id, page))
        if (taxonomy_id, page) in self.http_fail:
            return httpx.Response(400, json={})
        offsets = range(page * size, (page + 1) * size)
        if (taxonomy_id, page) in self.fail or self.bad_offsets.get(taxonomy_id, set()) & {
            *offsets
        }:
            return httpx.Response(200, json={"errors": [{"message": "Subgraph errors redacted"}]})
        found = self.products.get(taxonomy_id, [])
        total = self.totals.get(taxonomy_id, len(found))
        result = {
            "page": {"totalElements": total, "totalPages": -(-total // size)},
            "products": found[page * size : (page + 1) * size],
        }
        return httpx.Response(200, json={"data": {"s": result}})


@pytest.fixture
def ah() -> Iterator[FakeAH]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAH(router)


@pytest.fixture
def client() -> AHClient:
    settings = Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


INTERVAL = timedelta(days=7)


async def _slice(client: AHClient, budget: int, at: datetime, **kwargs: Any) -> SliceResult:
    return await crawl_slice(client, budget, at, interval=INTERVAL, **kwargs)


async def _catalogue(owner: Owner) -> dict[int, Any]:
    rows = await owner("select * from catalogue_product")
    return {row["webshop_id"]: row for row in rows}


async def _crawls(owner: Owner) -> list[Any]:
    return await owner("select * from catalogue_crawl order by id")


async def test_a_slice_stores_products_and_stops_at_its_budget(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}

    result = await _slice(client, 1, NOW)

    assert result == SliceResult(requests=1, products=2, started=True)
    assert ah.asked == [(100, 0)]
    stored = await _catalogue(owner)
    assert set(stored) == {1, 2}
    milk = stored[1]
    assert (milk["hq_id"], milk["title"], milk["sales_unit_size"]) == (1001, "Product 1", "500 g")
    assert (milk["shelf_cents"], milk["unit_price_cents"], milk["unit_price_unit"]) == (
        100,
        200,
        "kg",
    )
    assert (milk["nutri_score"], milk["taxonomy_id"], milk["gone_at"]) == ("C", 101, None)
    assert milk["last_seen_at"] == NOW
    taxonomy = {row["id"]: row for row in await owner("select * from taxonomy")}
    assert (taxonomy[101]["name"], taxonomy[101]["parent_id"]) == ("Melk", 100)
    [crawl] = await _crawls(owner)
    assert (crawl["todo"], crawl["next_page"], crawl["requests"]) == ("[100, 200]", 1, 1)
    assert crawl["finished_at"] is None


async def test_the_next_slices_go_on_until_the_crawl_finishes(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)],
        200: [_product(4, BREAD)],
    }
    await _slice(client, 1, NOW)
    later = NOW + timedelta(days=1)

    second = await _slice(client, 5, later)

    assert ah.asked == [(100, 0), (100, 1), (200, 0)]
    assert second == SliceResult(requests=2, products=2, finished=True)
    assert set(await _catalogue(owner)) == {1, 2, 3, 4}
    [crawl] = await _crawls(owner)
    assert (crawl["finished_at"], crawl["todo"], crawl["requests"]) == (later, "[]", 3)


async def test_a_product_is_gone_only_after_two_crawls_in_a_row_miss_it(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY)]}
    first = await _slice(client, 5, NOW)
    assert (first.finished, first.gone) == (True, 0)

    # The second crawl misses product 2, as a page shift during a crawl would.
    ah.products = {100: [_product(1, DAIRY)]}
    second_at = NOW + timedelta(days=31)
    second = await _slice(client, 5, second_at)
    assert (second.finished, second.gone) == (True, 0)
    assert (await _catalogue(owner))[2]["gone_at"] is None

    third_at = second_at + timedelta(days=31)
    third = await _slice(client, 5, third_at)
    assert (third.finished, third.gone) == (True, 1)
    stored = await _catalogue(owner)
    assert (stored[1]["gone_at"], stored[2]["gone_at"]) == (None, third_at)


async def test_a_product_missed_once_between_finds_is_never_gone(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    both = [_product(1, DAIRY), _product(2, DAIRY)]
    at = NOW
    for products in (both, [_product(1, DAIRY)], both, [_product(1, DAIRY)]):
        ah.products = {100: products}
        result = await _slice(client, 5, at)
        assert (result.finished, result.gone) == (True, 0)
        at += timedelta(days=31)

    assert (await _catalogue(owner))[2]["gone_at"] is None


async def test_a_product_found_again_is_no_longer_gone(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    await owner(
        "insert into catalogue_product (webshop_id, title, last_seen_at, gone_at)"
        " values (1, 'Back', $1, $1)",
        NOW - timedelta(days=40),
    )
    ah.products = {100: [_product(1, DAIRY)]}

    await _slice(client, 5, NOW)

    assert (await _catalogue(owner))[1]["gone_at"] is None


async def test_a_new_crawl_starts_only_after_the_interval(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    assert (await _slice(client, 5, NOW)).finished

    assert await _slice(client, 5, NOW + timedelta(days=3)) == SliceResult(skipped="not_due")
    forced = await _slice(client, 5, NOW + timedelta(days=3), new=True)
    assert forced.started and forced.finished
    assert await _slice(client, 5, NOW + timedelta(days=9)) == SliceResult(skipped="not_due")
    assert (await _slice(client, 5, NOW + timedelta(days=10))).started
    assert len(await _crawls(owner)) == 3


async def test_run_slice_uses_the_interval_setting(ah: FakeAH) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    daily = get_settings().model_copy(update={"catalogue_interval_days": 1})
    assert get_settings().catalogue_interval_days == 7

    assert (await run_slice(daily, now=NOW)).finished
    next_day = NOW + timedelta(days=1)
    assert (await run_slice(get_settings(), now=next_day)).skipped == "not_due"
    assert (await run_slice(daily, now=next_day)).started


def test_default_budget_holds_a_whole_crawl() -> None:
    assert get_settings().catalogue_requests_per_day == 400


def test_interval_is_at_least_a_day() -> None:
    with pytest.raises(ValidationError):
        get_settings().model_validate({**get_settings().model_dump(), "catalogue_interval_days": 0})


async def test_top_levels_from_stored_paths_are_crawled_too(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    await owner("insert into taxonomy (id, name, parent_id) values (300, 'Nieuw', null)")
    await owner("insert into taxonomy (id, name, parent_id) values (301, 'Onder', 300)")

    await _slice(client, 10, NOW)

    assert [taxonomy_id for taxonomy_id, _ in ah.asked] == [100, 200, 300]


async def test_a_category_at_the_result_cap_is_crawled_through_its_children(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "RESULT_CAP", 4)
    ah.products = {
        100: [_product(1, DAIRY), _product(2, [(100, "Zuivel"), (102, "Kaas")])],
        101: [_product(1, DAIRY)],
        102: [_product(2, [(100, "Zuivel"), (102, "Kaas")])],
    }
    ah.totals = {100: 4}
    # Category 103 has no product on page 0, so the stored taxonomy does not know it.
    ah.children = {100: [101, 102, 103]}

    await _slice(client, 10, NOW)

    assert ah.asked == [(100, 0), (101, 0), (102, 0), (103, 0), (200, 0)]


async def test_a_capped_category_whose_children_AH_does_not_list_is_read_as_far_as_it_goes(
    ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "RESULT_CAP", 4)
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY), _product(4, DAIRY)],
        101: [_product(1, DAIRY)],
    }
    ah.totals = {100: 4}

    await _slice(client, 10, NOW)

    assert ah.asked == [(100, 0), (100, 1), (101, 0), (200, 0)]


async def test_a_capped_category_with_an_empty_child_list_is_also_read_itself(
    ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "RESULT_CAP", 4)
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY), _product(4, DAIRY)],
        101: [_product(1, DAIRY)],
    }
    ah.totals = {100: 4}
    # AH lists no children, while the stored taxonomy knows category 101.
    ah.children = {100: []}

    await _slice(client, 10, NOW)

    assert ah.asked == [(100, 0), (100, 1), (101, 0), (200, 0)]


async def test_a_capped_category_without_children_is_read_up_to_the_cap(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = [(100, "Zuivel")]
    ah.products = {100: [_product(n, top) for n in range(1, 7)]}
    first = await _slice(client, 20, NOW)
    assert first.finished and set(await _catalogue(owner)) == {1, 2, 3, 4, 5, 6}

    # AH now caps the category at 4 and lists no children for it.
    monkeypatch.setattr(ah_catalogue, "RESULT_CAP", 4)
    ah.totals = {100: 4}
    ah.children = {100: []}
    at = NOW
    for _ in range(2):
        at += timedelta(days=31)
        ah.asked = []
        result = await _slice(client, 20, at)
        assert result.finished and result.gone == 0
        assert ah.asked == [(100, 0), (100, 1), (200, 0)]

    stored = await _catalogue(owner)
    assert all(row["gone_at"] is None for row in stored.values())
    crawl = (await _crawls(owner))[-1]
    [failure] = json.loads(crawl["failed"])
    assert (failure["category"], failure["page"]) == (100, 2)
    assert failure["error"].endswith(catalogue.BEYOND_CAP)
    # The category was searched by its one brand, which matches more than the cap; every
    # title has the same words, so the search is not split.
    assert ah.searched[-2:] == [(100, "AH", 0), (100, "AH", 1)]


TOP = [(100, "Zuivel")]


def _branded(webshop_id: int, brand: str, title: str) -> dict[str, Any]:
    return _product(webshop_id, TOP, brand=brand, title=title)


async def test_a_large_category_that_pages_through_is_not_split(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "REACH", 4)
    ah.products = {100: [_branded(n, "Merk", f"Ding {n}") for n in range(1, 6)]}

    result = await _slice(client, 20, NOW)

    assert result.finished and result.failed == ()
    assert ah.asked == [(100, 0), (100, 1), (100, 2), (200, 0)]
    assert ah.searched == []
    assert set(await _catalogue(owner)) == {1, 2, 3, 4, 5}


SPLIT_PRODUCTS = [
    _branded(1, "Unox", "Unox Tomatensoep"),
    _branded(2, "Knorr", "Knorr Saus"),
    _branded(3, "Unox", "Unox Kippensoep"),
    _branded(4, "Hak", "Hak Bonen"),
    # AH refuses the pages from here on.
    _branded(5, "Unox", "Unox Erwtensoep"),
    _branded(6, "Knorr", "Knorr Bouillon"),
]


async def test_a_category_paging_cannot_reach_is_read_per_brand(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "REACH", 4)
    ah.products = {100: SPLIT_PRODUCTS}
    ah.bad_offsets = {100: {4, 5}}

    result = await _slice(client, 20, NOW)

    assert result.finished and result.failed == ()
    # The refused page is not asked again in smaller pieces.
    assert ah.asked == [(100, 0), (100, 1), (100, 2), (200, 0)]
    # Hak's one product came last, so it scores 4, as Unox's two (1 + 3); Knorr has 2. The
    # products found reach the total after Knorr, so nothing more is asked.
    assert ah.searched == [(100, "Hak", 0), (100, "Unox", 0), (100, "Unox", 1), (100, "Knorr", 0)]
    assert set(await _catalogue(owner)) == {1, 2, 3, 4, 5, 6}
    [crawl] = await _crawls(owner)
    assert (json.loads(crawl["failed"]), crawl["requests"]) == ([], 8)


async def test_a_split_goes_on_in_the_next_slice(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "REACH", 4)
    ah.products = {100: SPLIT_PRODUCTS}
    ah.bad_offsets = {100: {4, 5}}

    first = await _slice(client, 4, NOW)

    assert first.requests == 4 and not first.finished
    [crawl] = await _crawls(owner)
    [split, rest] = json.loads(crawl["todo"])
    assert rest == 200
    assert (split["category"], split["total"], split["seen"]) == (100, 6, [1, 2, 3, 4])
    assert (split["queries"], split["at"], crawl["next_page"]) == (["Hak", "Unox", "Knorr"], 1, 0)

    second = await _slice(client, 20, NOW + timedelta(days=1))

    assert second.finished and second.requests == 4
    assert ah.searched[1:] == [(100, "Unox", 0), (100, "Unox", 1), (100, "Knorr", 0)]


async def test_a_search_beyond_the_reach_is_split_by_title_words(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ah_catalogue, "REACH", 4)
    ah.products = {
        100: [
            _branded(1, "Unox", "Unox soep tomaat"),
            _branded(2, "Unox", "Unox soep kip"),
            _branded(3, "Unox", "Unox saus kip"),
            _branded(4, "Unox", "Unox saus tomaat"),
            _branded(5, "Unox", "Unox saus room"),
            _branded(6, "Unox", "Unox soep groente"),
        ]
    }
    ah.bad_offsets = {100: {4, 5}}

    result = await _slice(client, 20, NOW)

    assert result.finished and result.failed == ()
    # "Unox" matches 6 products, more than paging reaches, so only its first 4 are read; their
    # words narrow it, leaving out "unox", which every title has.
    assert ah.searched == [
        (100, "Unox", 0),
        (100, "Unox", 1),
        (100, "Unox kip", 0),
        (100, "Unox saus", 0),
        (100, "Unox saus", 1),
        (100, "Unox soep", 0),
        (100, "Unox soep", 1),
    ]
    assert set(await _catalogue(owner)) == {1, 2, 3, 4, 5, 6}


async def test_products_searches_cannot_find_are_recorded_and_never_marked_gone(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    lost = _branded(7, "Zeldzaam", "Zeldzaam Olie")
    ah.products = {100: [*SPLIT_PRODUCTS, lost]}
    first = await _slice(client, 20, NOW)
    assert first.finished

    monkeypatch.setattr(ah_catalogue, "REACH", 4)
    ah.bad_offsets = {100: {4, 5, 6}}
    at = NOW
    for _ in range(2):
        at += timedelta(days=31)
        result = await _slice(client, 30, at)
        assert result.finished and result.gone == 0
        assert len(result.failed) == 1 and "6 of 7 products found" in result.failed[0]

    assert (await _catalogue(owner))[7]["gone_at"] is None
    [failure] = json.loads((await _crawls(owner))[-1]["failed"])
    assert (failure["category"], failure["page"]) == (100, 2)
    assert "Subgraph" in failure["error"]


async def test_a_page_of_unusable_products_does_not_end_its_category(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [
            _product(1, DAIRY, isDeactivated=True),
            _product(2, DAIRY, isDeactivated=True),
            _product(3, DAIRY),
        ]
    }

    await _slice(client, 10, NOW)

    assert (100, 1) in ah.asked
    assert set(await _catalogue(owner)) == {3}


async def test_a_refused_page_is_read_in_smaller_pieces(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY), _product(4, DAIRY)]
    }
    ah.bad_offsets = {100: {3}}

    result = await _slice(client, 20, NOW)

    assert result.error is None and result.finished
    assert len(result.failed) == 1 and "category 100 page 1" in result.failed[0]
    assert set(await _catalogue(owner)) == {1, 2, 3}
    [crawl] = await _crawls(owner)
    failures = json.loads(crawl["failed"])
    assert [(f["category"], f["page"]) for f in failures] == [(100, 1)]
    assert "Subgraph" in failures[0]["error"]
    assert crawl["last_error"] is None
    assert (200, 0) in ah.asked


async def test_a_page_read_in_pieces_of_unusable_products_does_not_end_its_category(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [
            _product(1, DAIRY),
            _product(2, DAIRY),
            _product(3, DAIRY, isDeactivated=True),
            _product(4, DAIRY, isDeactivated=True),
            _product(5, DAIRY),
        ]
    }
    ah.fail = {(100, 1)}

    result = await _slice(client, 20, NOW)

    assert result.failed == () and result.finished
    assert set(await _catalogue(owner)) == {1, 2, 5}


async def test_a_page_that_works_in_smaller_pieces_is_not_a_failure(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    ah.fail = {(100, 1)}

    result = await _slice(client, 20, NOW)

    assert result.failed == () and result.finished
    assert set(await _catalogue(owner)) == {1, 2, 3}


async def test_a_failed_category_continues_with_its_children_and_the_next_category(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)],
        101: [_product(3, DAIRY)],
    }
    ah.bad_offsets = {100: {2}}
    await owner("insert into taxonomy (id, name, parent_id) values (100, 'Zuivel', null)")
    await owner("insert into taxonomy (id, name, parent_id) values (101, 'Melk', 100)")

    result = await _slice(client, 20, NOW)

    assert result.finished and len(result.failed) == 1
    assert [asked for asked in ah.asked if asked[0] == 101] == [(101, 0)]
    assert set(await _catalogue(owner)) == {1, 2, 3}


async def test_products_of_a_failed_category_are_not_marked_gone(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {
        100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)],
        200: [_product(4, BREAD)],
    }
    await _slice(client, 20, NOW)
    # Later, AH refuses product 3's page and the bread is gone.
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    ah.bad_offsets = {100: {2}}
    second_at = NOW + timedelta(days=31)
    await _slice(client, 20, second_at)
    third = await _slice(client, 20, second_at + timedelta(days=31))

    assert third.finished and len(third.failed) == 1
    assert third.gone == 1
    stored = await _catalogue(owner)
    assert stored[3]["gone_at"] is None
    assert stored[4]["gone_at"] is not None


async def test_a_product_missed_after_a_crawl_that_failed_its_category_is_not_gone(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    await _slice(client, 20, NOW)
    # The second crawl cannot read the page that holds product 3.
    ah.bad_offsets = {100: {2}}
    second_at = NOW + timedelta(days=31)
    assert len((await _slice(client, 20, second_at)).failed) == 1
    # The third reads the category, and product 3 is missing: only one crawl has missed it.
    ah.bad_offsets = {}
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY)]}
    third = await _slice(client, 20, second_at + timedelta(days=31))

    assert third.finished and third.failed == () and third.gone == 0
    assert (await _catalogue(owner))[3]["gone_at"] is None


async def test_a_page_that_keeps_stopping_the_crawl_is_given_up(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)], 200: [_product(4, BREAD)]}
    ah.http_fail = {(100, 0)}
    day = NOW

    for _ in range(catalogue.MAX_STALLS):
        stopped = await _slice(client, 5, day)
        assert stopped.error is not None and not stopped.finished
        day += timedelta(days=1)
    result = await _slice(client, 5, day)

    assert result.error is None and result.finished
    assert len(result.failed) == 1 and "gave up" in result.failed[0]
    [crawl] = await _crawls(owner)
    assert (crawl["stalls"], [f["category"] for f in json.loads(crawl["failed"])]) == (0, [100])
    assert set(await _catalogue(owner)) == {4}


async def test_a_successful_page_resets_the_count_of_stops(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    ah.http_fail = {(100, 1)}
    await _slice(client, 5, NOW)
    [crawl] = await _crawls(owner)
    assert crawl["stalls"] == 1
    ah.http_fail = set()

    await _slice(client, 1, NOW + timedelta(days=1))

    [crawl] = await _crawls(owner)
    assert crawl["stalls"] == 0


async def test_an_ah_error_stops_the_slice_and_the_next_one_retries_that_page(
    ah: FakeAH, client: AHClient, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    ah.http_fail = {(100, 1)}

    result = await _slice(client, 5, NOW)

    assert (result.requests, result.products) == (2, 2)
    assert result.error is not None and "HTTP 400" in result.error
    [crawl] = await _crawls(owner)
    assert (crawl["next_page"], crawl["last_run_at"]) == (1, NOW)
    assert crawl["last_error"] is not None
    ah.http_fail = set()
    retry = await _slice(client, 5, NOW + timedelta(days=1))
    assert retry.finished and retry.error is None
    assert ah.asked[-3:] == [(100, 1), (100, 1), (200, 0)]


async def _session(owner: Owner) -> Any:
    [row] = await owner("select * from ah_anonymous_session")
    return row


async def test_the_first_slice_starts_an_anonymous_session_and_keeps_it(
    ah: FakeAH, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    settings = get_settings().model_copy(update={"catalogue_requests_per_day": 1})

    result = await run_slice(settings, now=NOW)

    assert result.requests == 1
    assert ah.anonymous == [{"clientId": "appie-ios"}]
    assert ah.tokens == ["Bearer AN1"]
    row = await _session(owner)
    assert "AN1" not in row["access_token_enc"] and "RN1" not in row["refresh_token_enc"]
    assert decrypt(row["access_token_enc"]) == "AN1"
    assert decrypt(row["refresh_token_enc"]) == "RN1"
    assert row["platform"] == "ios" and row["installation_id"]

    again = await run_slice(settings, now=NOW + timedelta(days=1))

    assert again.requests == 1
    assert len(ah.anonymous) == 1 and ah.refreshes == 0
    assert ah.tokens == ["Bearer AN1", "Bearer AN1"]
    assert (await _session(owner))["installation_id"] == row["installation_id"]


async def test_the_crawl_never_uses_a_users_login(
    ah: FakeAH, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("member")
    await link_account(
        user, TokenSet("A-member", "R-member", NOW + timedelta(hours=1), "m"), get_settings()
    )
    before = await owner("select * from ah_account where user_id = $1", user)
    ah.products = {100: [_product(1, DAIRY)]}

    result = await run_slice(get_settings(), budget=5, now=NOW)

    assert result.error is None and result.products == 1
    assert set(ah.tokens) == {"Bearer AN1"}
    assert ah.refreshes == 0
    assert await owner("select * from ah_account where user_id = $1", user) == before
    assert not hasattr(catalogue, "authorized_client")
    assert not await owner("select 1 from pg_proc where proname = 'bonnetje_catalogue_accounts'")


async def test_an_expiring_session_is_renewed_with_its_refresh_token(
    ah: FakeAH, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    await run_slice(get_settings(), budget=1, now=NOW)
    await owner("update ah_anonymous_session set access_expires_at = $1", NOW + timedelta(hours=2))

    result = await run_slice(get_settings(), budget=5, now=NOW + timedelta(days=1))

    assert result.error is None
    assert ah.refreshes == 1 and len(ah.anonymous) == 1
    assert ah.tokens[-1] == "Bearer A2"
    row = await _session(owner)
    assert decrypt(row["access_token_enc"]) == "A2"
    assert decrypt(row["refresh_token_enc"]) == "R2"


async def test_a_refused_refresh_token_gets_a_new_session_on_the_same_device(
    ah: FakeAH, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    await run_slice(get_settings(), budget=1, now=NOW)
    first = await _session(owner)
    await owner("update ah_anonymous_session set access_expires_at = null")
    ah.refresh_status = 401

    result = await run_slice(get_settings(), budget=5, now=NOW + timedelta(days=1))

    assert result.error is None
    assert ah.refreshes == 1 and len(ah.anonymous) == 2
    assert ah.tokens[-1] == "Bearer AN2"
    row = await _session(owner)
    assert decrypt(row["access_token_enc"]) == "AN2"
    assert (row["device_model"], row["device_os"], row["installation_id"]) == (
        first["device_model"],
        first["device_os"],
        first["installation_id"],
    )


async def test_a_rejected_token_is_renewed_once_and_the_slice_goes_on(
    ah: FakeAH, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    ah.rejections = 1

    result = await run_slice(get_settings(), budget=5, now=NOW)

    assert result.error is None and result.products == 1
    assert ah.refreshes == 1
    assert ah.tokens[0] == "Bearer AN1"
    assert set(ah.tokens[1:]) == {"Bearer A2"}


async def test_a_token_rejected_even_after_renewing_stops_the_slice(
    ah: FakeAH, owner: Owner
) -> None:
    ah.status = 401

    result = await run_slice(get_settings(), budget=5, now=NOW)

    assert result.requests == 1 and result.error is not None
    assert ah.tokens == ["Bearer AN1", "Bearer A2"]
    assert (await _session(owner))["access_expires_at"] is None
    [crawl] = await _crawls(owner)
    assert (crawl["stalls"], crawl["last_error"]) == (0, result.error)
    ah.status = 200
    ah.products = {100: [_product(1, DAIRY)]}

    retry = await run_slice(get_settings(), budget=5, now=NOW + timedelta(days=1))

    assert retry.error is None and ah.refreshes == 2


async def test_a_failed_renewal_stops_the_slice_without_blaming_the_page(
    ah: FakeAH, owner: Owner
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    await run_slice(get_settings(), budget=1, now=NOW)
    await owner("update ah_anonymous_session set access_expires_at = null")
    before = await _session(owner)
    ah.refresh_status = 503

    result = await run_slice(get_settings(), budget=5, now=NOW + timedelta(days=1))

    assert result.error is not None and "HTTP 503" in result.error
    assert len(ah.tokens) == 1
    assert (await _session(owner))["refresh_token_enc"] == before["refresh_token_enc"]
    [crawl] = await _crawls(owner)
    assert (crawl["stalls"], crawl["last_error"]) == (0, result.error)


async def test_a_slice_that_cannot_get_a_session_is_recorded_and_waits_a_day(
    ah: FakeAH, owner: Owner
) -> None:
    ah.anonymous_status = 503
    settings = get_settings().model_copy(update={"sync_hour": 6})
    noon = datetime(2026, 11, 22, 12, tzinfo=catalogue.AMSTERDAM)

    result = await run_daily_slice(settings, noon)

    assert result is not None and result.error is not None and "HTTP 503" in result.error
    assert ah.tokens == []
    assert not await owner("select 1 from ah_anonymous_session")
    [crawl] = await _crawls(owner)
    assert (crawl["last_error"], crawl["stalls"]) == (result.error, 0)
    sent = len(ah.anonymous)
    assert await run_daily_slice(settings, noon + timedelta(hours=1)) is None
    assert len(ah.anonymous) == sent
    next_day = await run_daily_slice(settings, noon + timedelta(days=1))
    assert next_day is not None and next_day.error is not None


async def test_a_slice_is_skipped_while_another_one_runs(ah: FakeAH) -> None:
    async with named_lock(catalogue.CRAWL_LOCK):
        result = await run_slice(get_settings(), budget=5, now=NOW)

    assert result.skipped == "busy"
    assert ah.tokens == [] and ah.anonymous == []


async def test_daily_slice_runs_once_a_day_after_the_sync_hour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[datetime] = []

    async def fake_run(settings: Settings, **kwargs: Any) -> SliceResult:
        calls.append(kwargs["now"])
        return SliceResult(requests=1)

    monkeypatch.setattr(catalogue, "run_slice", fake_run)
    settings = get_settings().model_copy(update={"sync_hour": 6})
    morning = datetime(2026, 11, 22, 5, tzinfo=catalogue.AMSTERDAM)
    noon = datetime(2026, 11, 22, 12, tzinfo=catalogue.AMSTERDAM)

    assert await run_daily_slice(settings, morning) is None
    assert (
        await run_daily_slice(settings.model_copy(update={"catalogue_enabled": False}), noon)
        is None
    )
    assert await run_daily_slice(settings, noon) == SliceResult(requests=1)
    assert calls == [noon]


async def test_daily_slice_skips_a_day_that_already_ran(
    ah: FakeAH, client: AHClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    ah.products = {100: [_product(1, DAIRY), _product(2, DAIRY), _product(3, DAIRY)]}
    noon = datetime(2026, 11, 22, 12, tzinfo=catalogue.AMSTERDAM)
    await _slice(client, 1, noon)
    calls: list[datetime] = []

    async def fake_run(settings: Settings, **kwargs: Any) -> SliceResult:
        calls.append(kwargs["now"])
        return SliceResult(requests=1)

    monkeypatch.setattr(catalogue, "run_slice", fake_run)
    settings = get_settings().model_copy(update={"sync_hour": 6})

    assert await run_daily_slice(settings, noon + timedelta(hours=3)) is None
    tomorrow = noon + timedelta(days=1)
    assert await run_daily_slice(settings, tomorrow) is not None
    assert calls == [tomorrow]


async def test_daily_slice_waits_for_the_next_crawl_to_be_due(
    ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ah.products = {100: [_product(1, DAIRY)]}
    noon = datetime(2026, 11, 22, 12, tzinfo=catalogue.AMSTERDAM)
    assert (await _slice(client, 5, noon)).finished

    async def fake_run(settings: Settings, **kwargs: Any) -> SliceResult:
        raise AssertionError("not due")

    monkeypatch.setattr(catalogue, "run_slice", fake_run)
    settings = get_settings().model_copy(update={"sync_hour": 6})
    assert await run_daily_slice(settings, noon + timedelta(days=5)) is None


def test_cli_runs_a_slice(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    seen: dict[str, Any] = {}

    async def fake_run(settings: Settings, **kwargs: Any) -> SliceResult:
        seen.update(kwargs)
        return SliceResult(requests=3, products=6)

    monkeypatch.setattr(cli, "run_slice", fake_run)

    code = cli.main(["crawl-catalogue", "--requests", "3", "--new"])

    assert code == 0
    assert (seen["budget"], seen["new"]) == (3, True)
    assert "requests: 3" in capsys.readouterr().out


def test_cli_reports_a_stopped_slice(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    async def fake_run(settings: Settings, **kwargs: Any) -> SliceResult:
        return SliceResult(requests=1, error="AH request failed")

    monkeypatch.setattr(cli, "run_slice", fake_run)

    assert cli.main(["crawl-catalogue"]) == 1
