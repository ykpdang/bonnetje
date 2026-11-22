"""Tests for rebuilding from stored AH responses and for check-ah."""

import copy
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import respx
from ah_fixtures import gql2_products, load_ah_fixture, receipt_pair, recorded_receipt_ids
from sqlalchemy import select

from bonnetje import cli
from bonnetje.ah import client as client_module
from bonnetje.ah.client import TokenSet
from bonnetje.ah.formats import (
    PRODUCT_FORMATS,
    RECEIPT_FORMATS,
    product_gql_1,
    product_gql_2,
    receipt_gql_1,
    receipt_gql_2,
)
from bonnetje.ah.parse import AHFormatError, ParsedReceipt
from bonnetje.config import Settings, get_settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import (
    AhAccount,
    AhUnparsed,
    Receipt,
    ReceiptLine,
)
from bonnetje.lines import select_lines
from bonnetje.rebuild import RebuildStats, check_ah, rebuild
from bonnetje.sync.discounts import allocate_discounts
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.receipts import parse_checked, store_receipt
from bonnetje.sync.tokens import link_account

MakeUser = Callable[[str], Awaitable[UUID]]
Owner = Callable[..., Awaitable[list[Any]]]
Pair = tuple[dict[str, Any], dict[str, Any]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point the sessions at the database as the app role, without request spacing or backoff."""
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
        await conn.execute("truncate hq_product, product, taxonomy, product_taxonomy cascade")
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


def recorded(count: int | None = None) -> list[Pair]:
    """Return the recorded receipts, newest first, as fresh copies."""
    return [receipt_pair(receipt_id) for receipt_id in recorded_receipt_ids()][:count]


def convert_fixture() -> dict[int, int]:
    mapping: dict[int, int] = {}
    for batch in load_ah_fixture("product_convert.json"):
        for index, hq_id in enumerate(batch["hq_ids"]):
            mapping[hq_id] = batch["response"]["data"][f"c{index}"]
    return mapping


def product_fixture() -> dict[int, dict[str, Any]]:
    products: dict[int, dict[str, Any]] = {}
    for batch in load_ah_fixture("products_gql.json"):
        for index, webshop_id in enumerate(batch["webshop_ids"]):
            products[webshop_id] = batch["response"]["data"][f"p{index}"]
    return products


async def store(user: UUID, pairs: list[Pair]) -> dict[str, int]:
    """Store receipts the way the sync does. Return receipt row ids by AH receipt id."""
    for item, detail in pairs:
        receipt, _ = parse_checked("receipt.gql.1", item, detail)
        async with user_session(user) as session:
            await store_receipt(
                session,
                user,
                "receipt.gql.1",
                receipt,
                {
                    "list_item": item,
                    "detail": detail,
                },
            )
    return {ah_id: row.id for ah_id, row in (await receipts_of(user)).items()}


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


def upper_case_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make receipt.gql.1 revision 2, which upper-cases line names."""
    original = receipt_gql_1.parse

    def parse(list_item: dict[str, Any], detail: dict[str, Any]) -> tuple[ParsedReceipt, list[str]]:
        receipt, warnings = original(list_item, detail)
        lines = [replace(line, name=line.name.upper() + "!") for line in receipt.lines]
        return replace(receipt, lines=lines), warnings

    monkeypatch.setattr(receipt_gql_1, "PARSER_REV", 2)
    monkeypatch.setattr(receipt_gql_1, "parse", parse)


def fake_format(
    monkeypatch: pytest.MonkeyPatch,
    parse: Callable[..., Any],
    format_id: str = "receipt.gql.99",
    registry: dict[str, ModuleType] = RECEIPT_FORMATS,
) -> None:
    """Register a format version at revision 1 that parses with the given function."""
    module = ModuleType(format_id.replace(".", "_"))
    vars(module).update(FORMAT_ID=format_id, PARSER_REV=1, parse=parse)
    monkeypatch.setitem(registry, format_id, module)


async def test_rebuild_after_parser_rev_bump(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("rebuild")
    pairs = recorded(3)
    ids = await store(user, pairs)
    upper_case_names(monkeypatch)

    stats = await rebuild()

    assert stats.receipts >= len(pairs)
    rows = await receipts_of(user)
    assert {ah_id: row.id for ah_id, row in rows.items()} == ids
    for item, detail in pairs:
        row = rows[item["id"]]
        assert (row.user_id, row.ah_format, row.parsed_with) == (
            user,
            "receipt.gql.1",
            "receipt.gql.1@2",
        )
        parsed, _ = receipt_gql_1.parse(item, detail)
        lines = await lines_of(user, row.id)
        assert [line.name for line in lines] == [line.name for line in parsed.lines]
        assert all(line.name.endswith("!") for line in lines)
        assert {line.user_id for line in lines} == {user}
        assert [line.discount_share_cents for line in lines] == allocate_discounts(
            parsed.lines, parsed.discounts
        )
        assert row.reconcile_diff_cents == 0


async def test_rebuild_skips_current_rows(make_user: MakeUser) -> None:
    user = await make_user("current")
    await store(user, recorded(2))
    assert await rebuild(user) == RebuildStats(0, 0, 0, 0)


async def test_rebuild_uses_each_receipts_own_format(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("own-format")
    pairs = recorded(2)
    await store(user, pairs)

    def reject(
        list_item: dict[str, Any], detail: dict[str, Any]
    ) -> tuple[ParsedReceipt, list[str]]:
        raise AHFormatError("receipt.gql.99", "receipt", "v1 shape")

    fake_format(monkeypatch, reject)
    upper_case_names(monkeypatch)

    stats = await rebuild(user)

    assert stats.receipts == len(pairs)
    for row in (await receipts_of(user)).values():
        assert (row.ah_format, row.parsed_with) == ("receipt.gql.1", "receipt.gql.1@2")
        assert all(line.name.endswith("!") for line in await lines_of(user, row.id))


async def test_rebuild_failure_keeps_receipt(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("broken")
    [pair] = recorded(1)
    ids = await store(user, [pair])
    before = await lines_of(user, ids[pair[0]["id"]])

    def reject(
        list_item: dict[str, Any], detail: dict[str, Any]
    ) -> tuple[ParsedReceipt, list[str]]:
        raise AHFormatError("receipt.gql.1", "total", "boom")

    monkeypatch.setattr(receipt_gql_1, "PARSER_REV", 2)
    monkeypatch.setattr(receipt_gql_1, "parse", reject)

    stats = await rebuild(user)

    assert (stats.receipts, stats.failed) == (0, 1)
    row = (await receipts_of(user))[pair[0]["id"]]
    assert row.parsed_with == "receipt.gql.1@1"
    assert [line.id for line in await lines_of(user, row.id)] == [line.id for line in before]


def renamed_total(pair: Pair) -> dict[str, Any]:
    """Return the raw data of a receipt whose detail calls its total grandTotal."""
    item, detail = copy.deepcopy(pair)
    detail["grandTotal"] = detail.pop("total")
    return {"list_item": item, "detail": detail}


def accept_grand_total(
    list_item: dict[str, Any], detail: dict[str, Any]
) -> tuple[ParsedReceipt, list[str]]:
    detail = dict(detail)
    if "grandTotal" in detail:
        detail["total"] = detail.pop("grandTotal")
    if detail.get("id") == "R0003":
        raise AHFormatError("receipt.gql.99", "products", "still wrong")
    return receipt_gql_1.parse(list_item, detail)


async def quarantine(user: UUID, ah_id: str, raw: dict[str, Any]) -> None:
    async with user_session(user) as session:
        session.add(
            AhUnparsed(
                user_id=user,
                kind="receipt",
                ah_id=ah_id,
                ah_format="receipt.gql.1",
                parsed_with="receipt.gql.1@1",
                raw=raw,
                error="Field required",
                field_path="total",
            )
        )


async def unparsed_of(user: UUID) -> dict[str, AhUnparsed]:
    async with user_session(user) as s:
        rows = (await s.execute(select(AhUnparsed))).scalars()
        return {row.ah_id: row for row in rows}


async def test_unquarantine_with_new_format(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("unquarantine")
    pairs = recorded(3)
    good, bad = pairs[1], pairs[2]
    await quarantine(user, "R0002", renamed_total(good))
    await quarantine(user, "R0003", renamed_total(bad))
    fake_format(monkeypatch, accept_grand_total)

    stats = await rebuild(user, quarantine_format="receipt.gql.99")

    assert (stats.unquarantined, stats.still_failing) == (1, 1)
    row = (await receipts_of(user))["R0002"]
    assert (row.ah_format, row.parsed_with) == ("receipt.gql.99", "receipt.gql.99@1")
    assert row.raw == renamed_total(good)
    parsed, _ = receipt_gql_1.parse(*good)
    lines = await lines_of(user, row.id)
    assert [line.hq_id for line in lines] == [line.hq_id for line in parsed.lines]
    assert [line.discount_share_cents for line in lines] == allocate_discounts(
        parsed.lines, parsed.discounts
    )
    rows = await unparsed_of(user)
    assert rows["R0002"].resolved_at is not None
    assert rows["R0003"].resolved_at is None
    assert (rows["R0003"].error, rows["R0003"].field_path) == ("still wrong", "products")
    assert "R0003" not in await receipts_of(user)


async def test_unquarantine_unknown_format_raises(make_user: MakeUser) -> None:
    user = await make_user("unknown")
    with pytest.raises(ValueError, match="receipt.gql.9"):
        await rebuild(user, quarantine_format="receipt.gql.9")


async def test_rebuild_products(owner: Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    webshop_id, raw = next(iter(product_fixture().items()))
    await owner(
        "insert into product (webshop_id, hq_id, title, raw, ah_format, parsed_with)"
        " values ($1, $2, 'old title', $3, 'product.gql.1', 'product.gql.1@1')",
        webshop_id,
        raw["hqId"],
        json.dumps(raw),
    )
    leaf = raw["taxonomies"][-1]["id"]
    monkeypatch.setattr(product_gql_1, "PARSER_REV", 2)

    stats = await rebuild()

    assert stats.products == 1
    rows = await owner("select title, hq_id, parsed_with from product")
    assert [tuple(row) for row in rows] == [(raw["title"], raw["hqId"], "product.gql.1@2")]
    links = await owner(
        "select taxonomy_id from product_taxonomy where webshop_id = $1", webshop_id
    )
    assert [row["taxonomy_id"] for row in links] == [leaf]


async def test_rebuild_gql2_product_sets_prices(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = next(
        raw
        for raw in gql2_products().values()
        if ((raw["priceV2"] or {}).get("discount") or {}).get("promotionType") == "NATIONAL"
    )
    fetched = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
    await owner(
        "insert into product (webshop_id, hq_id, title, raw, ah_format, parsed_with, fetched_at)"
        " values ($1, $2, 'old', $3, 'product.gql.2', 'product.gql.2@1', $4)",
        raw["id"],
        raw["hqId"],
        json.dumps(raw),
        fetched,
    )
    monkeypatch.setattr(product_gql_2, "PARSER_REV", 2)

    stats = await rebuild()

    assert stats.products == 1
    expected, _ = product_gql_2.parse(raw)
    [row] = await owner("select title, was_cents, now_cents, image_url, parsed_with from product")
    assert tuple(row) == (
        raw["title"],
        expected.was_cents,
        expected.now_cents,
        expected.image_url,
        "product.gql.2@2",
    )
    [price] = await owner("select observed_at, was_cents, offer from product_price")
    assert (price["observed_at"], price["was_cents"]) == (fetched, expected.was_cents)
    assert json.loads(price["offer"])["kind"] == "NATIONAL"


async def test_rebuild_gql2_receipt_keeps_its_extras(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("extras")
    item, detail = receipt_pair("R0003", "gql2")
    receipt, _ = parse_checked("receipt.gql.2", item, detail)
    async with user_session(user) as session:
        raw = {"list_item": item, "detail": detail}
        await store_receipt(session, user, "receipt.gql.2", receipt, raw)
    before = (await receipts_of(user))["R0003"]
    monkeypatch.setattr(receipt_gql_2, "PARSER_REV", 2)

    await rebuild(user)

    after = (await receipts_of(user))["R0003"]
    assert after.parsed_with == "receipt.gql.2@2"
    assert (after.extras, after.vat_cents, after.store_type) == (
        before.extras,
        before.vat_cents,
        before.store_type,
    )
    assert after.extras is not None and after.extras["payments"]


async def test_rebuild_product_corrects_open_size(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    webshop_id, raw = next(iter(product_fixture().items()))
    raw = {**raw, "salesUnitSize": "500 g"}
    await owner(
        "insert into product (webshop_id, hq_id, title, sales_unit_size, raw, ah_format,"
        " parsed_with) values ($1, $2, 't', '500 gram', $3, 'product.gql.1', 'product.gql.1@1')",
        webshop_id,
        raw["hqId"],
        json.dumps(raw),
    )
    await owner(
        "insert into product_size (webshop_id, sales_unit_size, valid_from, valid_to)"
        " values ($1, '400 gram', '-infinity', '2026-01-01'), ($1, '500 gram', '2026-01-01', null)",
        webshop_id,
    )
    monkeypatch.setattr(product_gql_1, "PARSER_REV", 2)

    await rebuild()

    rows = await owner(
        "select sales_unit_size, valid_to is null as open from product_size"
        " where webshop_id = $1 order by valid_from",
        webshop_id,
    )
    assert [tuple(row) for row in rows] == [("400 gram", False), ("500 g", True)]


async def test_unquarantine_product_with_new_format(
    make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("product-unquarantine")
    products = list(product_fixture().items())[:2]
    for webshop_id, raw in products:
        await owner(
            "insert into hq_product (hq_id, webshop_id) values ($1, $2)", raw["hqId"], webshop_id
        )
        renamed = dict(raw)
        renamed["name"] = renamed.pop("title")
        async with user_session(user) as session:
            session.add(
                AhUnparsed(
                    user_id=user,
                    kind="product",
                    ah_id=str(webshop_id),
                    ah_format="product.gql.1",
                    parsed_with="product.gql.1@1",
                    raw=renamed,
                    error="Field required",
                    field_path="title",
                )
            )
    # The second product now reports another hqId than it was converted from.
    await owner("update hq_product set hq_id = hq_id + 1 where webshop_id = $1", products[1][0])

    def accept_name(raw: dict[str, Any]) -> tuple[Any, list[str]]:
        raw = dict(raw)
        raw["title"] = raw.pop("name")
        return product_gql_1.parse(raw)

    fake_format(monkeypatch, accept_name, "product.gql.99", PRODUCT_FORMATS)

    stats = await rebuild(user, quarantine_format="product.gql.99")

    assert (stats.unquarantined, stats.still_failing) == (1, 1)
    (webshop_id, raw), (other_id, _) = products
    rows = await owner("select webshop_id, title, ah_format, parsed_with from product")
    assert [tuple(row) for row in rows] == [
        (webshop_id, raw["title"], "product.gql.99", "product.gql.99@1")
    ]
    unparsed = await unparsed_of(user)
    assert unparsed[str(webshop_id)].resolved_at is not None
    assert unparsed[str(other_id)].resolved_at is None
    assert unparsed[str(other_id)].field_path == "hqId"


async def test_rebuild_keeps_overrides(
    make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user("overrides")
    [pair] = recorded(1)
    ids = await store(user, [pair])
    receipt_id = ids[pair[0]["id"]]
    first, second = [line.hq_id for line in (await lines_of(user, receipt_id))[:2]]
    assert first is not None and second is not None
    await owner("insert into taxonomy (id, name, parent_id) values (9001, 'Top', null)")
    await owner("insert into taxonomy (id, name, parent_id) values (9002, 'Leaf', 9001)")
    await owner(
        "insert into product (webshop_id, hq_id, title) values (77001, $1, 'Product')", first
    )
    await owner("insert into hq_product (hq_id, webshop_id) values ($1, 77001)", first)
    await owner("insert into product_taxonomy (webshop_id, taxonomy_id) values (77001, 9002)")
    [group] = await owner(
        "insert into category_group (user_id, name) values ($1, 'Mine') returning id", user
    )
    await owner(
        "insert into category_group_member (group_id, user_id, taxonomy_id) values ($1, $2, 9002)",
        group["id"],
        user,
    )
    await owner(
        "insert into line_override (user_id, hq_id, category_group_id) values ($1, $2, $3)",
        user,
        second,
        group["id"],
    )

    async def groups() -> dict[int, str]:
        async with user_session(user) as session:
            lines = await select_lines(session, user, ReceiptLine.receipt_id == receipt_id)
        return {line.hq_id: line.group.key for line in lines if line.hq_id in (first, second)}

    before = await groups()
    assert before == {first: f"group:{group['id']}", second: f"group:{group['id']}"}
    upper_case_names(monkeypatch)

    await rebuild(user)

    assert all(line.name.endswith("!") for line in await lines_of(user, receipt_id))
    assert await groups() == before


async def test_rebuild_all_users_lists_every_user(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [await make_user("one"), await make_user("two")]
    for user in users:
        await store(user, recorded(1))
    upper_case_names(monkeypatch)

    await rebuild()

    for user in users:
        assert {row.parsed_with for row in (await receipts_of(user)).values()} == {
            "receipt.gql.1@2"
        }


async def test_all_user_ids_only_for_the_app_role(owner: Owner) -> None:
    [row] = await owner(
        "select prosecdef, proconfig,"
        " has_function_privilege('public', oid, 'execute') as public_may,"
        " has_function_privilege('bonnetje_app', oid, 'execute') as app_may"
        " from pg_proc where proname = 'bonnetje_all_user_ids'"
    )
    assert (row["prosecdef"], row["proconfig"]) == (True, ["search_path=public, pg_temp"])
    assert (row["public_may"], row["app_may"]) == (False, True)


class FakeAh:
    """Fake AH API for check-ah: one receipt, its detail, conversions and products.

    It serves the current formats' recordings. Only hq ids of recorded products convert.
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.item, self.detail = receipt_pair(recorded_receipt_ids()[0], "gql2")
        self.products = gql2_products()
        self.convert = {
            hq_id: webshop_id
            for hq_id, webshop_id in convert_fixture().items()
            if webshop_id in self.products
        }
        self.refresh_count = 0
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)
        router.post(REFRESH_URL).mock(side_effect=self._refresh)

    def _refresh(self, request: httpx.Request) -> httpx.Response:
        self.refresh_count += 1
        return httpx.Response(
            200,
            json={"access_token": "A2", "refresh_token": "R2", "expires_in": 7 * 24 * 3600},
        )

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        if "posReceiptsPage" in query:
            data: dict[str, Any] = {"posReceiptsPage": {"posReceipts": [copy.deepcopy(self.item)]}}
        elif "posReceiptDetails" in query:
            data = {"posReceiptDetails": copy.deepcopy(self.detail)}
        elif "productConvertId" in query:
            data = {
                f"c{alias}": self.convert.get(int(hq_id), -1)
                for alias, hq_id in re.findall(
                    r"c(\d+): productConvertId\(sourceId: (\d+)\)", query
                )
            }
        else:
            data = {
                f"p{alias}": copy.deepcopy(self.products.get(int(webshop_id)))
                for alias, webshop_id in re.findall(r"p(\d+): product\(id: (\d+)\)", query)
            }
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def ah() -> Iterator[FakeAh]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAh(router)


async def linked_user(make_user: MakeUser, expires_at: datetime) -> UUID:
    user = await make_user("check")
    await link_account(user, TokenSet("A1", "R1", expires_at, "member"), get_settings())
    return user


async def test_check_ah_ok(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user, datetime.now(UTC) + timedelta(days=7))
    assert await check_ah(user, get_settings()) == []
    assert await receipts_of(user) == {}
    assert ah.refresh_count == 0


async def test_check_ah_reports_missing_field(ah: FakeAh, make_user: MakeUser) -> None:
    del ah.detail["total"]
    user = await linked_user(make_user, datetime.now(UTC) + timedelta(days=7))
    problems = await check_ah(user, get_settings())
    assert len(problems) == 1
    assert "total" in problems[0]


async def test_check_ah_reports_product_problem(ah: FakeAh, make_user: MakeUser) -> None:
    for product in ah.products.values():
        del product["title"]
    user = await linked_user(make_user, datetime.now(UTC) + timedelta(days=7))
    problems = await check_ah(user, get_settings())
    assert len(problems) == 1
    assert "product.gql.2" in problems[0] and "title" in problems[0]


async def test_check_ah_refreshes_expired_token(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user, datetime.now(UTC) - timedelta(hours=1))
    assert await check_ah(user, get_settings()) == []
    assert ah.refresh_count == 1
    async with user_session(user) as s:
        account = await s.get(AhAccount, user)
    assert account is not None
    assert decrypt(account.refresh_token_enc) == "R2"


async def test_check_ah_refuses_while_account_locked(ah: FakeAh, make_user: MakeUser) -> None:
    user = await linked_user(make_user, datetime.now(UTC) - timedelta(hours=1))
    async with account_lock(user):
        with pytest.raises(AccountBusy):
            await check_ah(user, get_settings())
    assert ah.refresh_count == 0
    assert await check_ah(user, get_settings()) == []
    assert ah.refresh_count == 1


@pytest.mark.parametrize("state", ["queued", "running"])
async def test_check_ah_refuses_while_job_active(
    ah: FakeAh, make_user: MakeUser, owner: Owner, state: str
) -> None:
    user = await linked_user(make_user, datetime.now(UTC) - timedelta(hours=1))
    await owner("insert into sync_job (user_id, state) values ($1, $2)", user, state)
    with pytest.raises(AccountBusy, match="sync"):
        await check_ah(user, get_settings())
    assert ah.refresh_count == 0
    # The refusal releases the lock.
    async with account_lock(user):
        pass


def test_cli_check_ah_busy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def busy(user_id: UUID, settings: Settings) -> list[str]:
        raise AccountBusy("a sync is queued or running for this user")

    monkeypatch.setattr(cli, "check_ah", busy)
    assert cli.main(["check-ah", "--user", "00000000-0000-0000-0000-000000000001"]) == 1
    assert "a sync is queued or running" in capsys.readouterr().err


def test_cli_check_ah_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = "00000000-0000-0000-0000-000000000001"
    results: list[list[str]] = [[], ["receipt.gql.1: total: Field required"]]

    async def fake_check(user_id: UUID, settings: Settings) -> list[str]:
        assert str(user_id) == user
        return results.pop(0)

    monkeypatch.setattr(cli, "check_ah", fake_check)
    assert cli.main(["check-ah", "--user", user]) == 0
    assert capsys.readouterr().out == "OK\n"
    assert cli.main(["check-ah", "--user", user]) == 1
    assert capsys.readouterr().out == "receipt.gql.1: total: Field required\n"


def test_cli_rebuild_prints_stats(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[UUID | None, str | None]] = []

    async def fake_rebuild(
        user_id: UUID | None = None, *, quarantine_format: str | None = None
    ) -> RebuildStats:
        calls.append((user_id, quarantine_format))
        return RebuildStats(receipts=3, products=2, unquarantined=1, still_failing=0)

    monkeypatch.setattr(cli, "rebuild", fake_rebuild)
    assert cli.main(["rebuild", "--quarantine-format", "receipt.gql.2"]) == 0
    assert calls == [(None, "receipt.gql.2")]
    out = capsys.readouterr().out
    assert "receipts: 3" in out and "unquarantined: 1" in out
