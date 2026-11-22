"""Which products the stores users chose carry: AH's answers and the worker's checks."""

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHClient, RateLimiter
from bonnetje.ah.stores import (
    assortment_query,
    information_request,
    parse_assortment,
    parse_search,
    search_request,
    search_text,
)
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker
from bonnetje.sync import assortment
from bonnetje.sync.assortment import refresh_store, run_assortment
from bonnetje.sync.similar import Budget

Owner = Callable[..., Awaitable[list[Any]]]
MakeUser = Callable[[str], Awaitable[UUID]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
NOW = datetime(2026, 11, 22, 8, tzinfo=UTC)
ALIAS = re.compile(r"(p\d+): product\(id: (\d+)\)")
MARKTPLEIN = 1001
OTHER_STORE = 1210


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def fresh_state() -> None:
    assortment._spent = (date.min, 0)
    assortment._turn = 0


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
async def clean(owner: Owner) -> None:
    await owner(
        "truncate store_assortment, user_store, ah_store, catalogue_product, hq_product cascade"
    )
    await owner(
        "insert into taxonomy (id, name, parent_id) values (501, 'Mayo', null), (502, 'Kaas', null)"
        " on conflict do nothing"
    )
    await owner(
        "insert into ah_store (id, name, city, fetched_at) values"
        " ($1, 'Amsterdam Marktplein', 'Amsterdam', now()), ($2, 'Elders', 'Utrecht', now())",
        MARKTPLEIN,
        OTHER_STORE,
    )


class FakeAH:
    """Answers storeSpecificAssortmentStatus from statuses per store; ids in bad fail."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.statuses: dict[int, dict[int, str | None]] = {}
        self.bad: set[int] = set()
        self.asked: list[tuple[int | None, list[int]]] = []
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        aliases = ALIAS.findall(json.loads(request.content)["query"])
        store = request.headers.get("x-favorite-store-id")
        store_id = int(store) if store else None
        self.asked.append((store_id, [int(webshop_id) for _, webshop_id in aliases]))
        known = self.statuses.get(store_id or 0, {})
        data: dict[str, Any] = {}
        errors = []
        for alias, webshop_id in aliases:
            if int(webshop_id) in self.bad:
                data[alias] = None
                errors.append({"message": "boom", "path": [alias, "availability"]})
                continue
            status = known.get(int(webshop_id))
            data[alias] = {"availability": {"storeSpecificAssortmentStatus": status}}
        body: dict[str, Any] = {"data": data}
        if errors:
            body["errors"] = errors
        return httpx.Response(200, json=body)


@pytest.fixture
def ah() -> Iterator[FakeAH]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAH(router)


def _settings(**fields: Any) -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
        **fields,
    )


@pytest.fixture
def client() -> AHClient:
    return AHClient(_settings(), access_token="t", limiter=RateLimiter(10000))


async def _client_factory(settings: Settings, **_: object) -> AHClient:
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


async def _catalogue(owner: Owner, *rows: tuple[int, int | None, int]) -> None:
    """Add catalogue products as (webshop id, hq id, category)."""
    for webshop_id, hq_id, taxonomy_id in rows:
        await owner(
            "insert into catalogue_product (webshop_id, hq_id, title, taxonomy_id, last_seen_at)"
            " values ($1, $2, $3, $4, now())",
            webshop_id,
            hq_id,
            f"product {webshop_id}",
            taxonomy_id,
        )


async def _buys(owner: Owner, user: UUID, *products: tuple[int, int]) -> None:
    """Give a user a receipt with lines of products, as (hq id, webshop id)."""
    [receipt] = await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, $2, now(), 100) returning id",
        user,
        f"r-{user}",
    )
    for number, (hq_id, webshop_id) in enumerate(products):
        await owner(
            "insert into hq_product (hq_id, webshop_id) values ($1, $2) on conflict do nothing",
            hq_id,
            webshop_id,
        )
        await owner(
            "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
            " amount_cents) values ($1, $2, $3, $4, 'x', 1, 100)",
            receipt["id"],
            user,
            number,
            hq_id,
        )


async def _choose(owner: Owner, user: UUID, store_id: int) -> None:
    await owner("insert into user_store (user_id, store_id) values ($1, $2)", user, store_id)


async def _rows(owner: Owner, store_id: int) -> dict[int, Any]:
    rows = await owner("select * from store_assortment where store_id = $1", store_id)
    return {row["webshop_id"]: row for row in rows}


# ---- AH's queries and answers ----


def test_the_assortment_query_aliases_each_product() -> None:
    query = assortment_query([11, 12])
    assert ALIAS.findall(query) == [("p0", "11"), ("p1", "12")]
    assert "storeSpecificAssortmentStatus" in query


def test_answers_are_read_per_alias_with_nulls_and_errors() -> None:
    data = {
        "p0": {"availability": {"storeSpecificAssortmentStatus": "IN_ASSORTMENT"}},
        "p1": {"availability": {"storeSpecificAssortmentStatus": "NOT_IN_ASSORTMENT"}},
        "p2": {"availability": {"storeSpecificAssortmentStatus": None}},
        "p3": None,
        "p4": {"availability": None},
        "p5": {"availability": {"storeSpecificAssortmentStatus": "NOT_AT_THIS_PICKUP_POINT"}},
        "p6": None,
    }
    errors = [{"message": "x", "path": ["p6", "availability"]}, "junk", {"path": []}]
    ids = [10, 11, 12, 13, 14, 15, 16, 17]
    statuses, failed = parse_assortment(data, errors, ids)
    assert statuses == {
        10: "IN_ASSORTMENT",
        11: "NOT_IN_ASSORTMENT",
        12: None,
        13: None,
        14: None,
        15: None,
    }
    # p6 has an error; p7 is missing from the data altogether.
    assert failed == {16, 17}


def test_a_query_that_failed_as_a_whole_fails_every_product() -> None:
    statuses, failed = parse_assortment({}, [{"message": "Syntax error"}], [1, 2])
    assert statuses == {}
    assert failed == {1, 2}


def test_store_searches_take_postal_codes_and_places() -> None:
    assert search_text(" 1012 ab ") == "1012AB"
    assert search_text("1012") == "1012"
    assert search_text("  Amsterdam ") == "Amsterdam"
    query, variables = search_request("1012AB")
    assert "storesSearch(filter: {postalCode: $postalCode}" in query
    assert variables == {"postalCode": "1012AB"}
    assert information_request(1001)[1] == {"id": 1001}


def test_store_search_results_are_read_nearest_first_without_bad_or_repeated_ones() -> None:
    store = {
        "id": 1001,
        "name": "Amsterdam Marktplein",
        "storeType": "REGULAR",
        "address": {
            "street": "Marktplein",
            "houseNumber": "2",
            "houseNumberExtra": None,
            "postalCode": "1012AB",
            "city": "Amsterdam",
        },
    }
    data = {"storesSearch": {"result": [store, {"id": "x"}, {"id": 1301}, store]}}
    found = parse_search(data)
    assert [s.id for s in found] == [1001, 1301]
    assert (found[0].street, found[0].house_number, found[0].city) == ("Marktplein", "2", "Amsterdam")
    assert found[1].city is None
    assert parse_search({}) == []


# ---- the worker ----


async def test_bought_products_come_first_then_their_categories_then_the_rest(
    owner: Owner, make_user: MakeUser, ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assortment, "PER_REQUEST", 2)
    user = await make_user("shopper")
    await _catalogue(
        owner, (1, 101, 501), (2, 102, 501), (3, 103, 502), (4, None, 501), (5, 105, 502)
    )
    # Bought: product 3 (in the catalogue) and product 9 (only on receipts).
    await _buys(owner, user, (103, 3), (109, 9))
    await _choose(owner, user, MARKTPLEIN)

    # Product 5 shares product 3's category, so it may be an alternative.
    assert await assortment.due(MARKTPLEIN, NOW, 10) == [3, 9, 5, 1, 2]

    ah.statuses = {MARKTPLEIN: {3: "IN_ASSORTMENT", 9: "NOT_IN_ASSORTMENT", 1: None}}
    assert await refresh_store(client, MARKTPLEIN, NOW, Budget(1)) == 2
    # One request of two products, the store sent with it; product 4 is online only.
    assert ah.asked == [(MARKTPLEIN, [3, 9])]
    rows = await _rows(owner, MARKTPLEIN)
    assert {i: row["status"] for i, row in rows.items()} == {
        3: "IN_ASSORTMENT",
        9: "NOT_IN_ASSORTMENT",
    }
    assert await assortment.due(MARKTPLEIN, NOW, 10) == [5, 1, 2]


async def test_products_are_checked_in_batches_and_again_after_a_week(
    owner: Owner, make_user: MakeUser, ah: FakeAH, client: AHClient
) -> None:
    user = await make_user("shopper")
    await _catalogue(owner, *((i, 1000 + i, 501) for i in range(1, 121)))
    await _choose(owner, user, MARKTPLEIN)

    assert await refresh_store(client, MARKTPLEIN, NOW, Budget(10)) == 120
    assert [len(ids) for _, ids in ah.asked] == [50, 50, 20]
    assert await refresh_store(client, MARKTPLEIN, NOW + timedelta(days=6), Budget(10)) == 0
    assert len(ah.asked) == 3
    # A product new in the catalogue is checked at once, before the week is over.
    await _catalogue(owner, (500, 1500, 502))
    assert await refresh_store(client, MARKTPLEIN, NOW + timedelta(days=6), Budget(10)) == 1
    assert ah.asked[-1] == (MARKTPLEIN, [500])
    assert await refresh_store(client, MARKTPLEIN, NOW + timedelta(days=8), Budget(10)) == 120


async def test_a_product_ah_answers_with_an_error_keeps_its_status_and_is_retried_in_a_day(
    owner: Owner, make_user: MakeUser, ah: FakeAH, client: AHClient
) -> None:
    user = await make_user("shopper")
    await _catalogue(owner, (1, 101, 501), (2, 102, 501))
    await _choose(owner, user, MARKTPLEIN)
    ah.statuses = {MARKTPLEIN: {1: "IN_ASSORTMENT", 2: "IN_ASSORTMENT"}}
    await refresh_store(client, MARKTPLEIN, NOW, Budget(5))

    ah.bad = {2}
    later = NOW + timedelta(days=8)
    assert await refresh_store(client, MARKTPLEIN, later, Budget(5)) == 1
    rows = await _rows(owner, MARKTPLEIN)
    assert rows[2]["status"] == "IN_ASSORTMENT"
    assert rows[2]["checked_at"] == later - assortment.REFRESH + assortment.RETRY
    assert await assortment.due(MARKTPLEIN, later + timedelta(hours=12), 5) == []
    assert await assortment.due(MARKTPLEIN, later + timedelta(days=1, minutes=1), 5) == [2]


async def test_the_worker_checks_each_chosen_store_within_the_days_budget(
    owner: Owner, make_user: MakeUser, ah: FakeAH, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assortment, "PER_REQUEST", 1)
    monkeypatch.setattr(assortment, "PASS_REQUESTS", 2)
    monkeypatch.setattr(assortment, "anonymous_client", _client_factory)
    a, b = await make_user("a"), await make_user("b")
    await _catalogue(owner, *((i, 100 + i, 501) for i in range(1, 6)))
    await _choose(owner, a, MARKTPLEIN)
    await _choose(owner, b, OTHER_STORE)
    settings = _settings(assortment_requests_per_day=5)

    for minute in range(4):
        await run_assortment(settings, NOW + timedelta(minutes=minute))
    # Two requests a pass, five a day, the stores taking turns to go first.
    assert len(ah.asked) == 5
    assert [store for store, _ in ah.asked] == [
        MARKTPLEIN,
        MARKTPLEIN,
        OTHER_STORE,
        OTHER_STORE,
        MARKTPLEIN,
    ]
    await run_assortment(settings, NOW + timedelta(days=1))
    assert len(ah.asked) == 7


async def test_the_worker_does_nothing_without_a_chosen_store_or_when_switched_off(
    owner: Owner, make_user: MakeUser, ah: FakeAH, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assortment, "anonymous_client", _client_factory)
    await _catalogue(owner, (1, 101, 501))
    assert await run_assortment(_settings(), NOW) is None
    user = await make_user("shopper")
    await _choose(owner, user, MARKTPLEIN)
    assert await run_assortment(_settings(assortment_requests_per_day=0), NOW) is None
    assert await run_assortment(_settings(catalogue_enabled=False), NOW) is None
    assert ah.asked == []
    assert await run_assortment(_settings(), NOW) == 1
    assert ah.asked == [(MARKTPLEIN, [1])]
