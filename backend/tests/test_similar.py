"""Caching AH's similar products for the alternatives, refreshed by the worker."""

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHClient, AHError, RateLimiter
from bonnetje.ah.similar import parse_similar, similar_query
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker, system_session
from bonnetje.sync import similar
from bonnetje.sync.similar import mark_wanted, refresh_due, run_similar

Owner = Callable[..., Awaitable[list[Any]]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
NOW = datetime(2026, 11, 22, 8, tzinfo=UTC)
ALIAS = re.compile(r"(p\d+): productAlternatives\(id: (\d+), size: 10\)")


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
    similar._failures.clear()
    similar._spent = (date.min, 0)


async def _client_factory(settings: Settings, **_: object) -> AHClient:
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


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
    await owner("truncate ah_similar")


class FakeAH:
    """Answers productAlternatives with the ids in lists; ids in bad fail the request."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.lists: dict[int, list[int]] = {}
        self.bad: set[int] = set()
        self.asked: list[list[int]] = []
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        aliases = ALIAS.findall(json.loads(request.content)["query"])
        ids = [int(webshop_id) for _, webshop_id in aliases]
        self.asked.append(ids)
        if self.bad & set(ids):
            return httpx.Response(200, json={"errors": [{"message": "Product not found"}]})
        data = {
            alias: {"products": [{"id": i} for i in self.lists.get(int(webshop_id), [])]}
            for alias, webshop_id in aliases
        }
        return httpx.Response(200, json={"data": data})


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


async def _want(*webshop_ids: int, at: datetime = NOW) -> None:
    async with system_session() as session:
        await mark_wanted(session, webshop_ids, at)


async def _rows(owner: Owner) -> dict[int, Any]:
    return {row["webshop_id"]: row for row in await owner("select * from ah_similar")}


def test_the_query_aliases_each_product_and_the_answer_is_read_per_alias() -> None:
    query = similar_query([11, 12])
    assert ALIAS.findall(query) == [("p0", "11"), ("p1", "12")]
    data = {"p0": {"products": [{"id": 5}, {"id": "x"}, {"id": True}]}, "p1": None}
    assert parse_similar(data, [11, 12]) == {11: [5], 12: []}


async def test_wanted_products_are_read_in_batches_and_kept_for_a_week(
    owner: Owner, ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(similar, "PER_REQUEST", 2)
    ah.lists = {1: [7, 8], 2: [9], 3: []}
    await _want(1, 2, 3)

    assert await refresh_due(client, NOW) == 3

    assert ah.asked == [[1, 2], [3]]
    rows = await _rows(owner)
    assert {webshop_id: row["similar_ids"] for webshop_id, row in rows.items()} == {
        1: [7, 8],
        2: [9],
        3: [],
    }
    assert {row["fetched_at"] for row in rows.values()} == {NOW}

    assert await refresh_due(client, NOW + timedelta(days=6)) == 0
    assert await refresh_due(client, NOW + timedelta(days=8)) == 3
    assert len(ah.asked) == 4


async def test_a_refused_batch_is_split_in_halves_and_the_bad_product_retried_later(
    owner: Owner, ah: FakeAH, client: AHClient
) -> None:
    ah.lists = {1: [7], 3: [9]}
    ah.bad = {2}
    await _want(1, 2, 3)

    assert await refresh_due(client, NOW) == 2

    assert ah.asked == [[1, 2, 3], [1], [2, 3], [2], [3]]
    rows = await _rows(owner)
    assert [rows[i]["similar_ids"] for i in (1, 2, 3)] == [[7], None, [9]]
    # The bad product is not cached for a week; it is due again after RETRY.
    assert rows[2]["fetched_at"] == NOW - similar.REFRESH + similar.RETRY
    assert await refresh_due(client, NOW + timedelta(minutes=30)) == 0
    ah.bad = set()
    ah.lists[2] = [5]
    assert await refresh_due(client, NOW + timedelta(hours=2)) == 1
    assert (await _rows(owner))[2]["similar_ids"] == [5]


async def test_failures_back_off_longer_each_time(
    owner: Owner, ah: FakeAH, client: AHClient
) -> None:
    ah.bad = {2}
    await _want(2)
    now = NOW
    for hours in (1, 2, 4, 8):
        await refresh_due(client, now)
        row = (await _rows(owner))[2]
        assert row["fetched_at"] == now - similar.REFRESH + timedelta(hours=hours)
        now += timedelta(hours=hours, minutes=1)


async def test_every_batch_with_a_bad_product_stays_inside_the_request_budget(
    ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(similar, "PER_REQUEST", 8)
    ids = list(range(1, 49))
    ah.bad = {i for i in ids if i % 8 == 0}
    await _want(*ids)

    await refresh_due(client, NOW, similar.Budget(10))

    assert len(ah.asked) <= 10


async def test_a_failing_batch_does_not_hold_up_the_products_behind_it(
    owner: Owner, ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(similar, "PER_REQUEST", 1)

    async def refused(*_: object) -> dict[str, Any]:
        raise AHError("down")

    ah.lists = {1: [7], 2: [8]}
    await _want(1, 2)
    monkeypatch.setattr(client, "graphql", refused)
    with pytest.raises(AHError):
        await refresh_due(client, NOW)
    assert (await _rows(owner))[1]["fetched_at"] == NOW - similar.REFRESH + similar.RETRY
    # Product 1 waits; the next pass reaches product 2 first.
    assert await similar._due(NOW, 5) == [2]


async def test_the_worker_stops_asking_when_the_days_requests_are_used(
    ah: FakeAH, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(similar, "PER_REQUEST", 1)
    monkeypatch.setattr(similar, "anonymous_client", _client_factory)
    await _want(*range(1, 20))
    settings = _settings(similar_requests_per_day=3)

    await run_similar(settings, NOW)
    await run_similar(settings, NOW + timedelta(minutes=1))
    assert len(ah.asked) == 3
    await run_similar(settings, NOW + timedelta(days=1))
    assert len(ah.asked) == 6


async def test_a_pass_stops_after_its_time_limit(
    ah: FakeAH, client: AHClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(similar, "PER_REQUEST", 1)
    await _want(1, 2, 3)
    await refresh_due(client, NOW, similar.Budget(10, seconds=0))
    assert ah.asked == []


async def test_wanting_rarely_writes_and_unwanted_rows_are_forgotten(
    owner: Owner, ah: FakeAH, client: AHClient
) -> None:
    await _want(1, 2)
    await _want(1, at=NOW + timedelta(hours=12))
    assert (await _rows(owner))[1]["wanted_at"] == NOW
    await _want(1, at=NOW + timedelta(days=2))
    assert (await _rows(owner))[1]["wanted_at"] == NOW + timedelta(days=2)

    await refresh_due(client, NOW + timedelta(days=61))

    assert set(await _rows(owner)) == {1}
    assert ah.asked == [[1]]


async def test_the_worker_does_nothing_when_nothing_is_due_or_the_catalogue_is_off(
    owner: Owner, ah: FakeAH
) -> None:
    assert await run_similar(_settings(), NOW) is None
    await _want(1)
    assert await run_similar(_settings(catalogue_enabled=False), NOW) is None
    assert ah.asked == []
    assert list((await _rows(owner))[1]["similar_ids"] or []) == []
