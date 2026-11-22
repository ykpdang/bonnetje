"""Searching AH for categories during a sync, and storing estimates and suggestions."""

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from cryptography.fernet import Fernet
from sqlalchemy import select

from bonnetje import cli
from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHClient, AHError, RateLimiter, TokenSet
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import HqSuggestion, ProductEstimate, Taxonomy
from bonnetje.sync import estimate_command as command_module
from bonnetje.sync import estimates as estimates_module
from bonnetje.sync.estimate_command import estimate_for_user, estimate_users
from bonnetje.sync.estimates import EstimateStats, estimate_categories
from bonnetje.sync.lock import AccountBusy
from bonnetje.sync.tokens import link_account

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
NOW = datetime(2026, 11, 21, 12, tzinfo=UTC)
SNACKS = [{"id": 801, "name": "Snacks"}, {"id": 802, "name": "Vegetarische snacks"}]
JUICE = [{"id": 901, "name": "Fruit, verse sappen"}, {"id": 902, "name": "Verse sappen"}]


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


@pytest.fixture(autouse=True)
async def clean_shared_tables(owner_url: str) -> None:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute("truncate hq_product, product, taxonomy, product_taxonomy cascade")
    finally:
        await conn.close()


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


@pytest.fixture
def client() -> AHClient:
    settings = Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


class Search:
    """Fake AH product search: answers each text from a table, else with no products."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.results: dict[str, list[dict[str, Any]]] = {}
        self.texts: list[str] = []
        self.requests = 0
        self.fail_after: int | None = None
        self.rejected: set[str] = set()
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "productSearch" in body["query"]
        self.requests += 1
        if self.fail_after is not None and self.requests > self.fail_after:
            return httpx.Response(400, json={})
        variables = body["variables"]
        self.texts.extend(variables.values())
        if self.rejected & set(variables.values()):
            return httpx.Response(200, json={"errors": [{"message": "bad search"}]})
        data = {
            f"s{name.removeprefix('q')}": {"products": self.results.get(text, [])}
            for name, text in variables.items()
        }
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def search() -> Iterator[Search]:
    with respx.mock(assert_all_called=False) as router:
        yield Search(router)


def _id() -> int:
    return 10**9 + secrets.randbelow(10**9)


async def _receipt(owner: Owner, user: UUID, at: datetime = NOW) -> int:
    rows = await owner(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, $2, $3, 100) returning id",
        user,
        secrets.token_hex(6),
        at,
    )
    return rows[0]["id"]


async def _buy(owner: Owner, user: UUID, hq_id: int, name: str, at: datetime = NOW) -> None:
    receipt_id = await _receipt(owner, user, at)
    await owner(
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
        " amount_cents) values ($1, $2, 1, $3, $4, 1, 100)",
        receipt_id,
        user,
        hq_id,
        name,
    )


async def _product(
    owner: Owner, title: str, brand: str | None, *, category: bool = False
) -> tuple[int, int]:
    """Insert a product with an hq id. Return (hq_id, webshop_id)."""
    hq_id, webshop_id = _id(), _id()
    await owner(
        "insert into product (webshop_id, hq_id, title, brand) values ($1, $2, $3, $4)",
        webshop_id,
        hq_id,
        title,
        brand,
    )
    await owner(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $2, now())",
        hq_id,
        webshop_id,
    )
    if category:
        await owner("insert into taxonomy (id, name) values ($1, 'Kaas')", webshop_id)
        await owner(
            "insert into product_taxonomy (webshop_id, taxonomy_id) values ($1, $1)", webshop_id
        )
    return hq_id, webshop_id


async def _unresolved(owner: Owner) -> int:
    hq_id = _id()
    await owner(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, null, now())", hq_id
    )
    return hq_id


def _hit(webshop_id: int, title: str, brand: str, path: list[dict[str, Any]] | None) -> dict:
    return {"id": webshop_id, "title": title, "brand": brand, "taxonomyPath": path}


async def _run(client: AHClient, user: UUID, now: datetime = NOW, **kwargs: Any):
    async with user_session(user) as session:
        return await estimate_categories(session, client, user, now, **kwargs)


async def _estimates(user: UUID) -> dict[int, ProductEstimate]:
    async with user_session(user) as session:
        rows = (await session.execute(select(ProductEstimate))).scalars()
        return {row.webshop_id: row for row in rows}


async def _suggestions(user: UUID) -> dict[int, HqSuggestion]:
    async with user_session(user) as session:
        rows = (await session.execute(select(HqSuggestion))).scalars()
        return {row.hq_id: row for row in rows}


async def test_product_gets_the_category_of_a_similar_product(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id, webshop_id = await _product(owner, "Valess Crispy sticks met chili", "Valess")
    await _buy(owner, user, hq_id, "VALESS CRISP")
    search.results["Valess Crispy sticks met chili"] = [
        _hit(webshop_id, "Valess Crispy sticks met chili", "Valess", None),
        _hit(593687, "Valess Vega Crispy sticks met chili 2-pack", "Valess", SNACKS),
    ]

    stats = await _run(client, user)

    assert (stats.products, stats.estimated, stats.texts, stats.requests) == (1, 1, 0, 1)
    row = (await _estimates(user))[webshop_id]
    assert (row.taxonomy_id, row.source_webshop_id, row.score) == (802, 593687, 1.0)
    assert row.source_title == "Valess Vega Crispy sticks met chili 2-pack"
    assert row.searched_at == NOW
    async with user_session(user) as session:
        nodes = (await session.execute(select(Taxonomy).order_by(Taxonomy.id))).scalars().all()
    assert [(n.id, n.name, n.parent_id) for n in nodes] == [
        (801, "Snacks", None),
        (802, "Vegetarische snacks", 801),
    ]


async def test_product_without_an_estimate_gets_a_suggestion_from_the_same_search(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id, webshop_id = await _product(owner, "AH Kersen", "AH")
    await _buy(owner, user, hq_id, "AH KERSEN")
    search.results["AH Kersen"] = [
        _hit(webshop_id, "AH Kersen", "AH", None),
        _hit(7, "Hollandse kersen", "Fruitmasters", JUICE),
    ]

    stats = await _run(client, user)

    assert (stats.estimated, stats.product_suggested, stats.requests) == (0, 1, 1)
    row = (await _estimates(user))[webshop_id]
    assert row.taxonomy_id is None
    assert (row.suggested_taxonomy_id, row.suggested_webshop_id) == (902, 7)
    assert (row.suggested_title, row.suggested_score) == ("Hollandse kersen", 1.0)
    async with user_session(user) as session:
        assert await session.get(Taxonomy, 902) is not None


async def test_an_estimate_stores_no_suggestion(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id, webshop_id = await _product(owner, "AH Ciabatta", "AH")
    await _buy(owner, user, hq_id, "AH CIABATTA")
    search.results["AH Ciabatta"] = [_hit(8, "AH Ciabatta", "AH", SNACKS)]
    stats = await _run(client, user)
    assert (stats.estimated, stats.product_suggested) == (1, 0)
    row = (await _estimates(user))[webshop_id]
    assert (row.taxonomy_id, row.suggested_taxonomy_id) == (802, None)


async def test_no_match_is_searched_again_after_a_month_only(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id, webshop_id = await _product(owner, "Bolletje Chocoklokjes", "Bolletje")
    await _buy(owner, user, hq_id, "BOLLETJE CHOC")

    await _run(client, user)
    row = (await _estimates(user))[webshop_id]
    assert (row.taxonomy_id, row.source_webshop_id, row.score) == (None, None, None)

    await _run(client, user, NOW + timedelta(days=29))
    assert search.texts == ["Bolletje Chocoklokjes"]

    search.results["Bolletje Chocoklokjes"] = [_hit(5, "Bolletje Chocoklokjes", "Bolletje", SNACKS)]
    later = NOW + timedelta(days=31)
    stats = await _run(client, user, later)
    assert stats.estimated == 1
    row = (await _estimates(user))[webshop_id]
    assert (row.taxonomy_id, row.searched_at) == (802, later)

    # A product with an estimate is not searched again.
    await _run(client, user, later + timedelta(days=90))
    assert search.texts.count("Bolletje Chocoklokjes") == 2


async def test_products_with_a_category_or_of_others_are_not_searched(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user, other = await make_user("estimates"), await make_user("other")
    hq_cheese, _ = await _product(owner, "AH Jong belegen kaas", "AH", category=True)
    hq_theirs, _ = await _product(owner, "AH Ciabatta", "AH")
    await _buy(owner, user, hq_cheese, "AH KAAS")
    await _buy(owner, other, hq_theirs, "AH CIABATTA")

    stats = await _run(client, user)

    assert (stats.products, stats.texts, stats.requests) == (0, 0, 0)
    assert search.requests == 0


async def test_receipt_text_gets_a_suggestion(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id = await _unresolved(owner)
    await _buy(owner, user, hq_id, "AH ICE T", NOW - timedelta(days=3))
    await _buy(owner, user, hq_id, "AH ICE TEA")
    search.results["AH ICE TEA"] = [
        _hit(331304, "Lipton Ice tea", "Lipton", JUICE),
        _hit(9, "AH Ice tea peach koolzuurvrij", "AH", JUICE),
    ]

    stats = await _run(client, user)

    # The newest receipt text is searched.
    assert search.texts == ["AH ICE TEA"]
    assert (stats.texts, stats.suggested) == (1, 1)
    row = (await _suggestions(user))[hq_id]
    assert (row.query, row.taxonomy_id, row.source_webshop_id) == ("AH ICE TEA", 902, 9)
    assert (await _estimates(user)) == {}


async def test_overridden_receipt_products_are_not_searched(
    search: Search, client: AHClient, make_user: MakeUser, owner: Owner
) -> None:
    user = await make_user("estimates")
    hq_id = await _unresolved(owner)
    await _buy(owner, user, hq_id, "VERS BELEGD")
    await owner("insert into taxonomy (id, name) values (77, 'Brood')")
    await owner(
        "insert into line_override (user_id, hq_id, taxonomy_id) values ($1, $2, 77)", user, hq_id
    )
    stats = await _run(client, user)
    assert (stats.texts, search.requests) == (0, 0)


async def test_searches_are_limited_and_batched(
    search: Search,
    client: AHClient,
    make_user: MakeUser,
    owner: Owner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(estimates_module, "SEARCH_BATCH", 2)
    user = await make_user("estimates")
    for number in range(3):
        hq_id, _ = await _product(owner, f"Merk Product {number}", "Merk")
        await _buy(owner, user, hq_id, f"PRODUCT {number}")
    for number in range(2):
        await _buy(owner, user, await _unresolved(owner), f"WINKEL {number}")

    stats = await _run(client, user, max_searches=4)

    assert (stats.products, stats.texts, stats.remaining, stats.requests) == (3, 1, 1, 2)
    assert search.requests == 2
    assert len(search.texts) == 4
    stats = await _run(client, user)
    assert (stats.products, stats.texts, stats.remaining) == (0, 1, 0)


async def test_failed_request_keeps_earlier_batches(
    search: Search,
    client: AHClient,
    make_user: MakeUser,
    owner: Owner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(estimates_module, "SEARCH_BATCH", 1)
    user = await make_user("estimates")
    first_hq, first = await _product(owner, "Merk Een", "Merk")
    second_hq, second = await _product(owner, "Merk Twee", "Merk")
    await _buy(owner, user, first_hq, "EEN")
    await _buy(owner, user, second_hq, "TWEE")
    search.fail_after = 1
    async with user_session(user) as session:
        with pytest.raises(AHError):
            await estimate_categories(session, client, user, NOW)
    # Products are searched in webshop id order.
    assert set(await _estimates(user)) == {min(first, second)}


async def test_a_rejected_search_does_not_stop_the_others(
    search: Search,
    client: AHClient,
    make_user: MakeUser,
    owner: Owner,
) -> None:
    user = await make_user("estimates")
    webshops = []
    for number in range(3):
        hq_id, webshop_id = await _product(owner, f"Merk Product {number}", "Merk")
        await _buy(owner, user, hq_id, f"PRODUCT {number}")
        webshops.append(webshop_id)
    text_hq = await _unresolved(owner)
    await _buy(owner, user, text_hq, "WINKEL")
    search.rejected = {"Merk Product 1"}

    stats = await _run(client, user)

    assert (stats.products, stats.texts, stats.remaining) == (3, 1, 0)
    assert stats.requests == 1 + 4  # the batch, then each search alone
    assert set(await _estimates(user)) == set(webshops)
    assert (await _estimates(user))[webshops[1]].taxonomy_id is None
    assert set(await _suggestions(user)) == {text_hq}
    # The rejected search waits like a search without a match.
    search.requests = 0
    assert (await _run(client, user)).products == 0
    assert search.requests == 0


async def _linked(make_user: MakeUser) -> UUID:
    user = await make_user("command")
    await link_account(
        user, TokenSet("A1", "R1", datetime.now(UTC) + timedelta(days=7), "m"), get_settings()
    )
    return user


async def test_command_searches_the_whole_backlog(
    search: Search, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(estimates_module, "MAX_SEARCHES", 1)
    user = await _linked(make_user)
    for number in range(3):
        hq_id, _ = await _product(owner, f"Merk Product {number}", "Merk")
        await _buy(owner, user, hq_id, f"PRODUCT {number}")

    [(who, stats)] = await estimate_users(get_settings(), user)

    assert who == user
    assert isinstance(stats, EstimateStats)
    assert (stats.products, stats.remaining) == (3, 0)
    assert len(search.texts) == 3


async def test_command_commits_in_chunks_and_keeps_them_on_an_error(
    search: Search, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command_module, "CHUNK_SEARCHES", 2)
    monkeypatch.setattr(estimates_module, "SEARCH_BATCH", 2)
    user = await _linked(make_user)
    for number in range(5):
        hq_id, _ = await _product(owner, f"Merk Product {number}", "Merk")
        await _buy(owner, user, hq_id, f"PRODUCT {number}")
    search.fail_after = 2

    stats = await estimate_for_user(user, get_settings())

    assert (stats.products, stats.remaining, stats.requests) == (4, 1, 2)
    assert stats.error is not None
    assert len(await _estimates(user)) == 4


async def test_command_stops_when_a_sync_arrives(
    search: Search, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command_module, "CHUNK_SEARCHES", 2)
    user = await _linked(make_user)
    for number in range(5):
        hq_id, _ = await _product(owner, f"Merk Product {number}", "Merk")
        await _buy(owner, user, hq_id, f"PRODUCT {number}")
    original = command_module.estimate_categories

    async def then_queue(*args: Any, **kwargs: Any) -> EstimateStats:
        stats = await original(*args, **kwargs)
        await owner("insert into sync_job (user_id, state) values ($1, 'queued')", user)
        return stats

    monkeypatch.setattr(command_module, "estimate_categories", then_queue)

    stats = await estimate_for_user(user, get_settings())

    assert (stats.products, stats.remaining, stats.error) == (2, 3, None)
    assert len(await _estimates(user)) == 2


async def test_command_refuses_while_a_sync_waits(
    search: Search, make_user: MakeUser, owner: Owner
) -> None:
    user = await _linked(make_user)
    await owner("insert into sync_job (user_id, state) values ($1, 'queued')", user)
    with pytest.raises(AccountBusy):
        await estimate_for_user(user, get_settings())
    assert search.requests == 0


def test_cli_prints_stats_and_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = UUID("00000000-0000-0000-0000-000000000001")
    answers: list[list[tuple[UUID, EstimateStats | str]]] = [
        [(user, EstimateStats(products=3, estimated=1, requests=1))],
        [(user, "AH request failed")],
    ]

    async def fake(settings: Any, user_id: UUID | None = None) -> Any:
        return answers.pop(0)

    monkeypatch.setattr(cli, "estimate_users", fake)
    assert cli.main(["estimate-categories", "--user", str(user)]) == 0
    assert f"user {user}: products: 3, estimated: 1" in capsys.readouterr().out
    assert cli.main(["estimate-categories"]) == 1
    assert "failed: AH request failed" in capsys.readouterr().out
