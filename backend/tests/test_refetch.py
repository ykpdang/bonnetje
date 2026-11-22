"""Tests for fetching stored receipts again with the current receipt format."""

import copy
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from ah_fixtures import gql2_products, receipt_pair, recorded_receipt_ids
from sqlalchemy import select

from bonnetje import cli
from bonnetje.ah import client as client_module
from bonnetje.ah.client import TokenSet
from bonnetje.ah.formats import receipt_gql_2
from bonnetje.config import get_settings
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import Receipt, ReceiptLine
from bonnetje.sync import refetch as refetch_module
from bonnetje.sync.discounts import allocate_discounts
from bonnetje.sync.receipts import parse_checked, store_receipt
from bonnetje.sync.refetch import RefetchStats, refetch_receipts, refetch_users
from bonnetje.sync.tokens import link_account

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point the sessions at the database as the app role, without request spacing."""
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    monkeypatch.setenv("BONNETJE_AH_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(client_module, "MAX_JITTER_SECONDS", 0.0)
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
def owner(owner_url: str) -> Owner:
    """Return a coroutine function that runs one statement as the owner and returns its rows."""
    dsn = owner_url.replace("+asyncpg", "")

    async def _run(sql: str, *args: object) -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return _run


class FakeAh:
    """Fake AH API answering receipt detail queries with the receipt.gql.2 recordings.

    Every hq id converts to the webshop id with the same number, and that product is a copy of
    a recorded product.gql.2 response under that id; product_ids lists the products asked for.
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.details: dict[str, Any] = {
            receipt_id: receipt_pair(receipt_id, "gql2")[1] for receipt_id in recorded_receipt_ids()
        }
        self.requests: list[str] = []
        self.queries: list[str] = []
        self.product_ids: list[int] = []
        self.on_request: Callable[[], Awaitable[None]] | None = None
        self.errors: set[str] = set()
        self.template = next(iter(gql2_products().values()))
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)

    def _product(self, webshop_id: int) -> dict[str, Any]:
        product = copy.deepcopy(self.template)
        product["id"] = product["hqId"] = webshop_id
        return product

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "productConvertId" in body["query"]:
            data = {
                f"c{alias}": int(hq_id)
                for alias, hq_id in re.findall(
                    r"c(\d+): productConvertId\(sourceId: (\d+)\)", body["query"]
                )
            }
            return httpx.Response(200, json={"data": data})
        if "product(id:" in body["query"]:
            asked = re.findall(r"p(\d+): product\(id: (\d+)\)", body["query"])
            self.product_ids.extend(int(webshop_id) for _, webshop_id in asked)
            data = {f"p{alias}": self._product(int(webshop_id)) for alias, webshop_id in asked}
            return httpx.Response(200, json={"data": data})
        receipt_id = body["variables"]["id"]
        self.requests.append(receipt_id)
        self.queries.append(body["query"])
        if receipt_id in self.errors:
            return httpx.Response(200, json={"errors": [{"message": "receipt not found"}]})
        detail = copy.deepcopy(self.details.get(receipt_id))
        return httpx.Response(200, json={"data": {"posReceiptDetails": detail}})


@pytest.fixture
def ah() -> Iterator[FakeAh]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAh(router)


async def linked_user(make_user: MakeUser) -> UUID:
    user = await make_user("refetch")
    tokens = TokenSet("A1", "R1", datetime.now(UTC) + timedelta(days=7), "member")
    await link_account(user, tokens, get_settings())
    return user


async def store_gql1(user: UUID, ids: list[str]) -> None:
    """Store receipts the way a sync with receipt.gql.1 did."""
    for receipt_id in ids:
        item, detail = receipt_pair(receipt_id)
        receipt, _ = parse_checked("receipt.gql.1", item, detail)
        async with user_session(user) as session:
            raw = {"list_item": item, "detail": detail}
            await store_receipt(session, user, "receipt.gql.1", receipt, raw)


async def store_gql2(user: UUID, ids: list[str]) -> None:
    """Store receipts already in the current format."""
    for receipt_id in ids:
        item, detail = receipt_pair(receipt_id, "gql2")
        receipt, _ = parse_checked("receipt.gql.2", item, detail)
        async with user_session(user) as session:
            raw = {"list_item": item, "detail": detail}
            await store_receipt(session, user, "receipt.gql.2", receipt, raw)


def receipts_only(stats: RefetchStats) -> RefetchStats:
    """Return stats with the product counts cleared."""
    return replace(
        stats,
        products_refetched=0,
        products_converted=0,
        products_failed=0,
        products_remaining=0,
    )


async def line_hq_ids(user: UUID) -> list[int]:
    async with user_session(user) as s:
        rows = await s.execute(
            select(ReceiptLine.hq_id).where(ReceiptLine.hq_id.is_not(None)).distinct()
        )
        return sorted(hq_id for hq_id in rows.scalars() if hq_id is not None)


async def receipts_of(user: UUID) -> dict[str, Receipt]:
    async with user_session(user) as s:
        rows = (await s.execute(select(Receipt).where(Receipt.user_id == user))).scalars()
        return {row.ah_receipt_id: row for row in rows}


async def lines_of(user: UUID, receipt_id: int) -> list[ReceiptLine]:
    async with user_session(user) as s:
        rows = await s.execute(
            select(ReceiptLine)
            .where(ReceiptLine.receipt_id == receipt_id)
            .order_by(ReceiptLine.line_no)
        )
        return list(rows.scalars())


IDS = ["R0001", "R0002", "R0003"]


async def test_refetch_stores_the_current_format_and_keeps_lines(
    ah: FakeAh, make_user: MakeUser
) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, IDS)
    before = await receipts_of(user)
    line_ids = {
        ah_id: [line.id for line in await lines_of(user, row.id)] for ah_id, row in before.items()
    }

    stats = await refetch_receipts(user, get_settings())

    assert receipts_only(stats) == RefetchStats(refetched=3)
    assert sorted(ah.requests) == IDS
    assert all(query == receipt_gql_2.DETAIL_QUERY for query in ah.queries)
    after = await receipts_of(user)
    for ah_id, row in after.items():
        item, detail = receipt_pair(ah_id, "gql2")
        assert (row.ah_format, row.parsed_with) == ("receipt.gql.2", "receipt.gql.2@1")
        assert row.raw == {"list_item": item, "detail": detail}
        assert row.purchased_at == before[ah_id].purchased_at
        assert row.total_cents == before[ah_id].total_cents
        assert row.store_type == "AH_REGULAR"
        assert row.extras is not None and row.extras["payments"]
        assert row.vat_cents is not None
        assert [line.id for line in await lines_of(user, row.id)] == line_ids[ah_id]


async def test_refetch_twice_asks_nothing_the_second_time(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, IDS)
    stats = await refetch_receipts(user, get_settings())
    assert (stats.refetched, stats.products_refetched > 0) == (3, True)
    first = await receipts_of(user)
    ah.requests.clear()
    ah.product_ids.clear()

    stats = await refetch_receipts(user, get_settings())

    assert stats == RefetchStats()
    assert ah.requests == [] and ah.product_ids == []
    second = await receipts_of(user)
    assert {k: (v.raw, v.parsed_with) for k, v in second.items()} == {
        k: (v.raw, v.parsed_with) for k, v in first.items()
    }


async def test_refetch_replaces_lines_that_ah_reports_differently(
    ah: FakeAh, make_user: MakeUser
) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, ["R0001"])
    detail = ah.details["R0001"]
    detail["products"][0]["amount"]["amount"] = round(
        detail["products"][0]["amount"]["amount"] + 1, 2
    )
    detail["total"]["amount"] = round(detail["total"]["amount"] + 1, 2)

    stats = await refetch_receipts(user, get_settings())

    assert (stats.refetched, stats.lines_changed) == (1, 1)
    row = (await receipts_of(user))["R0001"]
    item = receipt_pair("R0001", "gql2")[0]
    parsed, _ = receipt_gql_2.parse(item, detail)
    lines = await lines_of(user, row.id)
    assert [line.amount_cents for line in lines] == [line.amount_cents for line in parsed.lines]
    assert [line.discount_share_cents for line in lines] == allocate_discounts(
        parsed.lines, parsed.discounts
    )
    assert row.reconcile_diff_cents == 0


async def test_refetch_keeps_receipts_ah_no_longer_has(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, ["R0001", "R0002"])
    ah.details["R0001"] = None
    ah.errors.add("R0002")

    stats = await refetch_receipts(user, get_settings())

    assert receipts_only(stats) == RefetchStats(missing=2)
    assert {row.ah_format for row in (await receipts_of(user)).values()} == {"receipt.gql.1"}


async def test_refetch_keeps_receipts_whose_new_detail_fails(
    ah: FakeAh, make_user: MakeUser
) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, ["R0001", "R0002"])
    del ah.details["R0001"]["total"]

    stats = await refetch_receipts(user, get_settings())

    assert receipts_only(stats) == RefetchStats(refetched=1, failed=1)
    rows = await receipts_of(user)
    assert (rows["R0001"].ah_format, rows["R0002"].ah_format) == ("receipt.gql.1", "receipt.gql.2")


async def test_refetch_never_stores_personal_fields(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, ["R0001"])
    ah.details["R0001"]["memberId"] = "123456789"
    ah.details["R0001"]["bonusCardId"] = "2620000000000"

    await refetch_receipts(user, get_settings())

    raw = json.dumps((await receipts_of(user))["R0001"].raw)
    assert "memberId" not in raw and "bonusCardId" not in raw and "123456789" not in raw


async def test_refetch_waits_for_a_queued_sync(
    ah: FakeAh, make_user: MakeUser, owner: Owner
) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, IDS)
    await owner("insert into sync_job (user_id, state) values ($1, 'queued')", user)

    stats = await refetch_receipts(user, get_settings())

    assert receipts_only(stats) == RefetchStats(remaining=3)
    assert stats.products_remaining == len(await line_hq_ids(user))
    assert ah.requests == [] and ah.product_ids == []


async def test_refetch_stops_between_chunks_when_a_sync_arrives(
    ah: FakeAh, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user)
    await store_gql1(user, IDS)
    monkeypatch.setattr(refetch_module, "REFETCH_CHUNK", 2)
    real = refetch_module._refetch_one
    calls = 0

    async def then_queue_a_sync(*args: Any) -> None:
        nonlocal calls
        await real(*args)
        calls += 1
        if calls == 2:
            await owner("insert into sync_job (user_id, state) values ($1, 'queued')", user)

    monkeypatch.setattr(refetch_module, "_refetch_one", then_queue_a_sync)

    stats = await refetch_receipts(user, get_settings())

    assert receipts_only(stats) == RefetchStats(refetched=2, remaining=1)
    await owner("delete from sync_job where user_id = $1", user)
    monkeypatch.setattr(refetch_module, "_refetch_one", real)
    assert receipts_only(await refetch_receipts(user, get_settings())) == RefetchStats(refetched=1)
    assert {row.ah_format for row in (await receipts_of(user)).values()} == {"receipt.gql.2"}


async def test_refetch_users_skips_accounts_that_need_relinking(
    ah: FakeAh, make_user: MakeUser, owner: Owner
) -> None:
    usable = await linked_user(make_user)
    relink = await linked_user(make_user)
    unlinked = await make_user("none")
    for user in (usable, relink, unlinked):
        await store_gql1(user, ["R0001"])
    await owner("update ah_account set status = 'needs_relink' where user_id = $1", relink)

    results = dict(await refetch_users(get_settings()))

    assert receipts_only(results[usable]) == RefetchStats(refetched=1)
    assert relink not in results and unlinked not in results


async def test_refetch_fetches_stale_products_when_no_receipt_is_stale(
    ah: FakeAh, make_user: MakeUser, owner: Owner
) -> None:
    user = await linked_user(make_user)
    await store_gql2(user, IDS)
    hq_ids = await line_hq_ids(user)
    assert len(hq_ids) >= 3

    first = await refetch_receipts(user, get_settings())

    assert first == RefetchStats(products_refetched=len(hq_ids), products_converted=len(hq_ids))
    assert ah.requests == []
    assert sorted(ah.product_ids) == hq_ids

    old_format, past_interval, fresh = hq_ids[0], hq_ids[1], hq_ids[2:]
    await owner(
        "update product set ah_format = 'product.gql.1', parsed_with = 'product.gql.1@1'"
        " where webshop_id = $1",
        old_format,
    )
    await owner(
        "update product set fetched_at = $2 where webshop_id = $1",
        past_interval,
        datetime.now(UTC) - timedelta(days=400),
    )
    ah.product_ids.clear()

    second = await refetch_receipts(user, get_settings())

    assert second == RefetchStats(products_refetched=2)
    assert sorted(ah.product_ids) == sorted([old_format, past_interval])
    assert not set(fresh) & set(ah.product_ids)
    formats = await owner("select distinct ah_format from product")
    assert [row["ah_format"] for row in formats] == ["product.gql.2"]


async def test_refetch_refetches_products_in_chunks_and_gives_way_to_a_sync(
    ah: FakeAh, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user)
    await store_gql2(user, IDS)
    hq_ids = await line_hq_ids(user)
    monkeypatch.setattr(refetch_module, "PRODUCT_CHUNK", 2)
    real = refetch_module._refetch_products
    calls = 0

    async def then_queue_a_sync(*args: Any) -> None:
        nonlocal calls
        await real(*args)
        calls += 1
        if calls == 1:
            await owner("insert into sync_job (user_id, state) values ($1, 'queued')", user)

    monkeypatch.setattr(refetch_module, "_refetch_products", then_queue_a_sync)

    stats = await refetch_receipts(user, get_settings())

    assert stats.products_refetched == 2
    assert stats.products_remaining == len(hq_ids) - 2
    await owner("delete from sync_job where user_id = $1", user)
    monkeypatch.setattr(refetch_module, "_refetch_products", real)
    rest = await refetch_receipts(user, get_settings())
    assert (rest.products_refetched, rest.products_remaining) == (len(hq_ids) - 2, 0)


def test_cli_refetch_prints_stats_and_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = UUID("00000000-0000-0000-0000-000000000001")
    answers = [
        [(user, RefetchStats(refetched=3, lines_changed=1, products_refetched=7))],
        [(user, RefetchStats(refetched=1, remaining=2))],
        [(user, RefetchStats(products_remaining=4))],
    ]
    calls: list[UUID | None] = []

    async def fake(settings: Any, user_id: UUID | None = None) -> list[tuple[UUID, RefetchStats]]:
        calls.append(user_id)
        return answers.pop(0)

    monkeypatch.setattr(cli, "refetch_users", fake)
    assert cli.main(["refetch", "--user", str(user)]) == 0
    out = capsys.readouterr().out
    assert f"user {user}: refetched: 3, lines_changed: 1" in out
    assert "products_refetched: 7" in out
    assert cli.main(["refetch-receipts"]) == 1
    assert "run the command again" in capsys.readouterr().err
    assert cli.main(["refetch"]) == 1
    assert calls == [user, None, None]
