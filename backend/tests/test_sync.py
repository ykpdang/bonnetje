"""Tests for the per-account receipt sync."""

import asyncio
import copy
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
from ah_fixtures import receipt_pair, recorded_receipt_ids
from sqlalchemy import select

from bonnetje.ah import client as client_module
from bonnetje.ah.client import AHAuthError, AHError, TokenSet
from bonnetje.ah.device import ANDROID_DEVICES, IOS_DEVICES, DeviceProfile
from bonnetje.ah.formats import CURRENT_RECEIPT_FORMAT, parse_receipt
from bonnetje.ah.parse import AHFormatError
from bonnetje.config import Settings, get_settings
from bonnetje.crypto import decrypt
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.db.models import (
    AhAccount,
    AhUnparsed,
    HqProduct,
    HqSuggestion,
    Receipt,
    ReceiptDiscount,
    ReceiptLine,
)
from bonnetje.sync import estimates as estimates_module
from bonnetje.sync import lock as lock_module
from bonnetje.sync import receipts as receipts_module
from bonnetje.sync.discounts import allocate_discounts
from bonnetje.sync.lock import AccountBusy, account_lock
from bonnetje.sync.products import ResolveStats
from bonnetje.sync.receipts import UNRECONCILED, sync_account
from bonnetje.sync.tokens import AccountNotLinked, LoginExpired, authorized_client, link_account

MakeUser = Callable[[str], Awaitable[UUID]]
Pair = tuple[dict[str, Any], dict[str, Any]]
GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
BULK_URL = "https://api.ah.nl/mobile-services/product/search/v2/products"
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point user_session at the database as the app role, without request spacing or backoff."""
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
def settings() -> Settings:
    return get_settings()


def recorded(count: int | None = None) -> list[Pair]:
    """Return the recorded receipts, newest first, as fresh copies."""
    return [receipt_pair(receipt_id, "gql2") for receipt_id in recorded_receipt_ids()][:count]


def cloned(count: int) -> list[Pair]:
    """Return count receipts made from the recorded ones, each with its own id."""
    pairs = recorded()
    result: list[Pair] = []
    for number in range(count):
        item, detail = copy.deepcopy(pairs[number % len(pairs)])
        item["id"] = detail["id"] = f"C{number:04d}"
        result.append((item, detail))
    return result


class FakeAh:
    """Fake AH API serving a receipt list, receipt details and empty product lookups."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.receipts: list[Pair] = recorded()
        self.list_offsets: list[int] = []
        self.detail_requests: list[str] = []
        self.converted: list[int] = []
        self.searches: list[str] = []
        self.search_status = 200
        self.list_status = 200
        # Statuses for the next list requests, used up one per request before list_status.
        self.list_statuses: list[int] = []
        self.refresh_status = 200
        self.refresh_count = 0
        self.refresh_authorizations: list[str | None] = []
        self.authorizations: list[str] = []
        self.user_agents: list[str] = []
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)
        router.post(REFRESH_URL).mock(side_effect=self._refresh)
        router.get(BULK_URL).mock(return_value=httpx.Response(200, json=[]))

    def _refresh(self, request: httpx.Request) -> httpx.Response:
        self.refresh_count += 1
        self.user_agents.append(request.headers["user-agent"])
        self.refresh_authorizations.append(request.headers.get("Authorization"))
        if self.refresh_status != 200:
            return httpx.Response(self.refresh_status, json={"reason": "INVALID_TOKEN"})
        return httpx.Response(
            200,
            json={"access_token": "A2", "refresh_token": "R2", "expires_in": 7 * 24 * 3600},
        )

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        query, variables = body["query"], body.get("variables") or {}
        self.authorizations.append(request.headers.get("Authorization", ""))
        self.user_agents.append(request.headers["user-agent"])
        if "posReceiptsPage" in query:
            self.list_offsets.append(variables["offset"])
            status = self.list_statuses.pop(0) if self.list_statuses else self.list_status
            if status != 200:
                return httpx.Response(status, json={})
            start = variables["offset"]
            page = [item for item, _ in self.receipts[start : start + variables["limit"]]]
            data: dict[str, Any] = {
                "posReceiptsPage": {
                    "pagination": {
                        "offset": start,
                        "limit": variables["limit"],
                        "totalElements": len(self.receipts),
                    },
                    "posReceipts": copy.deepcopy(page),
                }
            }
        elif "posReceiptDetails" in query:
            self.detail_requests.append(variables["id"])
            details = {detail["id"]: detail for _, detail in self.receipts}
            data = {"posReceiptDetails": copy.deepcopy(details[variables["id"]])}
        elif "productConvertId" in query:
            pairs = re.findall(r"c(\d+): productConvertId\(sourceId: (\d+)\)", query)
            self.converted.extend(int(hq_id) for _, hq_id in pairs)
            data = {f"c{alias}": -1 for alias, _ in pairs}
        elif "productSearch" in query:
            self.searches.extend(variables.values())
            if self.search_status != 200:
                return httpx.Response(self.search_status, json={})
            data = {f"s{index}": {"products": []} for index in range(len(variables))}
        else:
            raise AssertionError(f"unexpected query {query[:40]}")
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def ah() -> Iterator[FakeAh]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAh(router)


async def linked_user(
    make_user: MakeUser, settings: Settings, expires_at: datetime = NOW + timedelta(days=7)
) -> UUID:
    user = await make_user("sync")
    await link_account(user, TokenSet("A1", "R1", expires_at, "member"), settings)
    return user


async def account(user: UUID) -> AhAccount:
    async with user_session(user) as s:
        row = await s.get(AhAccount, user)
    assert row is not None
    return row


async def stored_receipts(user: UUID) -> dict[str, Receipt]:
    async with user_session(user) as s:
        rows = (await s.execute(select(Receipt).where(Receipt.user_id == user))).scalars()
        return {row.ah_receipt_id: row for row in rows}


async def test_first_sync_imports_all(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == len(ah.receipts)
    receipts = await stored_receipts(user)
    assert set(receipts) == {item["id"] for item, _ in ah.receipts}
    async with user_session(user) as s:
        lines = (await s.execute(select(ReceiptLine).order_by(ReceiptLine.line_no))).scalars()
        discounts = (await s.execute(select(ReceiptDiscount))).scalars()
        lines_by_receipt: dict[int, list[ReceiptLine]] = {}
        for line in lines:
            lines_by_receipt.setdefault(line.receipt_id, []).append(line)
        discounts_by_receipt: dict[int, list[ReceiptDiscount]] = {}
        for discount in discounts:
            discounts_by_receipt.setdefault(discount.receipt_id, []).append(discount)
        converted = set((await s.execute(select(HqProduct.hq_id))).scalars())
    for item, detail in ah.receipts:
        parsed, _ = parse_receipt(CURRENT_RECEIPT_FORMAT, item, detail)
        row = receipts[item["id"]]
        assert (row.total_cents, row.stamps_cents, row.reconcile_diff_cents) == (
            parsed.total_cents,
            parsed.stamps_cents,
            0,
        )
        stored_lines = lines_by_receipt[row.id]
        assert [line.hq_id for line in stored_lines] == [line.hq_id for line in parsed.lines]
        assert [line.discount_share_cents for line in stored_lines] == allocate_discounts(
            parsed.lines, parsed.discounts
        )
        assert sorted(d.amount_cents for d in discounts_by_receipt.get(row.id, [])) == sorted(
            d.amount_cents for d in parsed.discounts
        )
        assert {line.hq_id for line in parsed.lines} <= converted
    state = await account(user)
    assert (state.last_sync_at, state.last_sync_error, state.last_sync_warning) == (
        NOW,
        None,
        None,
    )
    assert ah.refresh_count == 0


async def test_pages_through_all(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    ah.receipts = cloned(60)
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 60
    assert ah.list_offsets == [0, 50, 100]
    assert len(await stored_receipts(user)) == 60


async def test_incremental_stops_at_known(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    newest, *older = recorded()
    ah.receipts = older
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    ah.receipts = [newest, *older]
    ah.detail_requests.clear()
    ah.list_offsets.clear()
    ah.converted.clear()
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 1
    assert ah.detail_requests == [newest[0]["id"]]
    assert ah.list_offsets == [0]
    assert set(ah.converted) <= {product["id"] for product in newest[1]["products"]}
    assert len(await stored_receipts(user)) == len(older) + 1


async def test_rotated_token_saved_before_failure(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings, expires_at=NOW + timedelta(hours=1))
    ah.list_status = 500
    with pytest.raises(AHError):
        await sync_account(user, settings, now=NOW)
    assert ah.list_offsets == [0, 0, 0, 0]
    assert set(ah.authorizations) == {"Bearer A2"}
    state = await account(user)
    assert decrypt(state.refresh_token_enc) == "R2"
    assert decrypt(state.access_token_enc) == "A2"
    assert state.last_sync_error is not None
    assert "HTTP 500" in state.last_sync_error
    assert "R2" not in state.last_sync_error


async def test_refresh_sends_no_access_token(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings, expires_at=NOW + timedelta(hours=1))
    await sync_account(user, settings, now=NOW)
    assert ah.refresh_authorizations == [None]
    assert ah.authorizations
    assert set(ah.authorizations) == {"Bearer A2"}


async def test_every_request_uses_the_accounts_stored_profile(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await make_user("device")
    tokens = TokenSet("A1", "R1", NOW + timedelta(hours=1), "member")
    await link_account(user, tokens, settings, DeviceProfile("iPhone15,4", "18.7"))
    await sync_account(user, settings, now=NOW)
    expected = "Appie/9.28 (iPhone15,4; iPhone; CPU OS 18_7 like Mac OS X)"
    assert ah.refresh_count == 1
    assert len(ah.user_agents) > 1
    assert set(ah.user_agents) == {expected}


async def test_android_account_keeps_its_platform_for_every_request(
    ah: FakeAh, make_user: MakeUser, settings: Settings, owner_url: str
) -> None:
    user = await make_user("android")
    tokens = TokenSet("A1", "R1", NOW + timedelta(hours=1), "member")
    await link_account(user, tokens, settings, DeviceProfile("Google Pixel 9", "16", "android"))
    await sync_account(user, settings, now=NOW)
    expected = "Appie/9.49.0 (Android 16-API36; Android; Google Pixel 9)"
    assert ah.refresh_count == 1
    assert set(ah.user_agents) == {expected}
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "update ah_account set device_model = null, device_os = null where user_id = $1",
            user,
        )
    finally:
        await conn.close()
    await sync_account(user, settings, now=NOW)
    state = await account(user)
    assert state.platform == "android"
    assert state.device_model is not None and state.device_os is not None
    assert state.device_os in ANDROID_DEVICES[state.device_model]


async def test_link_without_a_profile_stores_a_listed_one(
    make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings)
    state = await account(user)
    assert state.device_model is not None and state.device_os is not None
    assert state.device_os in IOS_DEVICES[state.device_model]


async def test_missing_profile_is_assigned_once_and_kept(
    ah: FakeAh, make_user: MakeUser, settings: Settings, owner_url: str
) -> None:
    user = await linked_user(make_user, settings)
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "update ah_account set device_model = null, device_os = null where user_id = $1",
            user,
        )
    finally:
        await conn.close()
    await sync_account(user, settings, now=NOW)
    first = await account(user)
    assert first.device_model is not None and first.device_os is not None
    assert first.device_os in IOS_DEVICES[first.device_model]
    agent = DeviceProfile(first.device_model, first.device_os).user_agent("9.28")
    assert set(ah.user_agents) == {agent}
    ah.user_agents.clear()
    await sync_account(user, settings, now=NOW)
    second = await account(user)
    assert (second.device_model, second.device_os) == (first.device_model, first.device_os)
    assert set(ah.user_agents) == {agent}


async def test_installation_id_is_stable_per_account_and_new_on_relink(
    make_user: MakeUser, settings: Settings, owner_url: str
) -> None:
    user = await linked_user(make_user, settings)
    stored = (await account(user)).installation_id
    assert stored
    seen = set()
    for _ in range(2):
        async with account_lock(user):
            client = await authorized_client(user, settings, path="test", now=NOW)
        assert client.device.installation_id
        seen.add(client.device.installation_id)
        await client.aclose()
    assert seen == {stored}
    await link_account(user, TokenSet("A9", "R9", NOW + timedelta(days=7), "member"), settings)
    relinked = (await account(user)).installation_id
    assert relinked and relinked != stored


async def test_missing_installation_id_is_assigned_once_and_kept(
    make_user: MakeUser, settings: Settings, owner_url: str
) -> None:
    user = await linked_user(make_user, settings)
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute("update ah_account set installation_id = null where user_id = $1", user)
    finally:
        await conn.close()
    async with account_lock(user):
        client = await authorized_client(user, settings, path="test", now=NOW)
    await client.aclose()
    first = (await account(user)).installation_id
    assert first
    assert client.device.installation_id == first
    async with account_lock(user):
        client = await authorized_client(user, settings, path="test", now=NOW)
    await client.aclose()
    assert client.device.installation_id == first
    assert (await account(user)).installation_id == first


async def test_rejected_access_token_is_refreshed_once_and_the_request_sent_again(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings)
    ah.list_statuses = [401]
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == len(ah.receipts)
    assert ah.refresh_count == 1
    assert ah.authorizations[0] == "Bearer A1"
    assert set(ah.authorizations[1:]) == {"Bearer A2"}
    state = await account(user)
    assert (state.status, decrypt(state.refresh_token_enc)) == ("ok", "R2")


async def test_token_rejected_after_its_refresh_stops_and_refreshes_next_time(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings)
    ah.list_status = 401
    with pytest.raises(AHAuthError):
        await sync_account(user, settings, now=NOW)
    assert ah.refresh_count == 1
    assert ah.list_offsets == [0, 0]
    state = await account(user)
    assert (state.status, state.access_expires_at) == ("ok", None)
    ah.list_status = 200
    await sync_account(user, settings, now=NOW)
    assert ah.refresh_count == 2


async def test_not_linked_raises(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await make_user("unlinked")
    with pytest.raises(AccountNotLinked):
        await sync_account(user, settings, now=NOW)


async def test_link_resets_status(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await linked_user(make_user, settings, expires_at=NOW + timedelta(hours=1))
    ah.refresh_status = 401
    with pytest.raises(LoginExpired):
        await sync_account(user, settings, now=NOW)
    await link_account(user, TokenSet("A3", "R3", NOW + timedelta(days=7), "member"), settings)
    state = await account(user)
    assert (state.status, state.last_sync_error) == ("ok", None)
    assert state.refresh_token_enc != "R3"
    assert decrypt(state.refresh_token_enc) == "R3"


async def test_progress_called(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await linked_user(make_user, settings)
    calls: list[tuple[int, int | None]] = []

    async def progress(done: int, total: int | None) -> None:
        calls.append((done, total))

    await sync_account(user, settings, now=NOW, progress=progress)
    count = len(ah.receipts)
    assert calls[-1] == (count, count)
    assert [done for done, _ in calls if done] == list(range(1, count + 1))


async def test_receipt_stores_format(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    receipts = await stored_receipts(user)
    for item, detail in ah.receipts:
        row = receipts[item["id"]]
        assert (row.ah_format, row.parsed_with) == ("receipt.gql.2", "receipt.gql.2@1")
        assert row.raw == {"list_item": item, "detail": detail}


async def test_format_error_quarantines_and_stops(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    # The list is newest first and the sync works oldest first, so R0002 is the second.
    ah.receipts = recorded(3)
    saved = ah.receipts[1][1].pop("products")
    user = await linked_user(make_user, settings)
    with pytest.raises(AHFormatError):
        await sync_account(user, settings, now=NOW)
    assert ah.detail_requests == ["R0003", "R0002"]
    assert set(await stored_receipts(user)) == {"R0003"}
    async with user_session(user) as s:
        unparsed = (await s.execute(select(AhUnparsed))).scalar_one()
    assert (unparsed.kind, unparsed.ah_id, unparsed.field_path) == ("receipt", "R0002", "products")
    assert (unparsed.ah_format, unparsed.parsed_with) == ("receipt.gql.2", "receipt.gql.2@1")
    assert unparsed.raw is not None
    assert unparsed.raw["list_item"]["id"] == "R0002"
    state = await account(user)
    assert state.last_sync_error is not None
    assert "receipt.gql.2" in state.last_sync_error
    assert "products" in state.last_sync_error

    ah.receipts[1][1]["products"] = saved
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 2
    assert set(await stored_receipts(user)) == {"R0001", "R0002", "R0003"}


async def test_range_error_names_format(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    ah.receipts = recorded(1)
    ah.receipts[0][1]["products"][0]["quantity"] = 5000.0
    user = await linked_user(make_user, settings)
    with pytest.raises(AHFormatError):
        await sync_account(user, settings, now=NOW)
    async with user_session(user) as s:
        unparsed = (await s.execute(select(AhUnparsed))).scalar_one()
    assert (unparsed.ah_format, unparsed.field_path) == ("receipt.gql.2", "lines.0.quantity")
    state = await account(user)
    assert state.last_sync_error is not None
    assert state.last_sync_error.startswith("receipt.gql.2: lines.0.quantity")


def add_ten_cents(pair: Pair) -> None:
    total = pair[1]["total"]
    total["amount"] = round(total["amount"] + 0.10, 2)


async def test_many_unreconciled_stops(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    ah.receipts = recorded(6)
    add_ten_cents(ah.receipts[0])
    add_ten_cents(ah.receipts[3])
    user = await linked_user(make_user, settings)
    with pytest.raises(AHFormatError):
        await sync_account(user, settings, now=NOW)
    assert len(await stored_receipts(user)) == 6
    state = await account(user)
    assert state.last_sync_error == "Receipts don't add up: AH may have changed its format"


@pytest.mark.parametrize(
    ("count", "off_by_ten_cents", "warning"),
    [
        (10, [2], None),
        (10, [0, 1], None),
        (4, [0, 1, 2, 3], UNRECONCILED),
    ],
    ids=["single", "two-recent", "below-five"],
)
async def test_a_few_unreconciled_receipts_do_not_stop_the_sync(
    ah: FakeAh,
    make_user: MakeUser,
    settings: Settings,
    count: int,
    off_by_ten_cents: list[int],
    warning: str | None,
) -> None:
    ah.receipts = recorded(count)
    for index in off_by_ten_cents:
        add_ten_cents(ah.receipts[index])
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == count
    receipts = await stored_receipts(user)
    for index in off_by_ten_cents:
        assert receipts[ah.receipts[index][0]["id"]].reconcile_diff_cents == 10
    state = await account(user)
    assert state.last_sync_error is None
    assert state.last_sync_warning == warning


async def test_recent_unreconciled_warns_across_syncs(
    ah: FakeAh, make_user: MakeUser, settings: Settings, owner_url: str
) -> None:
    newest = recorded(3)
    older = recorded()[3:]
    ah.receipts = older
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    assert (await account(user)).last_sync_warning is None

    # Each later sync brings fewer than five new receipts, so only the rolling check sees them.
    for pair in newest:
        add_ten_cents(pair)
    ah.receipts = [newest[2], *older]
    await sync_account(user, settings, now=NOW)
    ah.receipts = [*newest, *older]
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 2
    state = await account(user)
    assert (state.last_sync_error, state.last_sync_warning) == (None, UNRECONCILED)

    # The warning stays while the condition holds, and goes once the receipts add up.
    await sync_account(user, settings, now=NOW)
    assert (await account(user)).last_sync_warning == UNRECONCILED
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute("update receipt set reconcile_diff_cents = 0 where user_id = $1", user)
    finally:
        await conn.close()
    await sync_account(user, settings, now=NOW)
    assert (await account(user)).last_sync_warning is None


async def test_sync_waits_for_account_lock(
    ah: FakeAh, make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings, expires_at=NOW + timedelta(hours=1))
    monkeypatch.setattr(receipts_module, "SYNC_LOCK_WAIT_SECONDS", 0.0)
    async with account_lock(user):
        with pytest.raises(AccountBusy):
            await sync_account(user, settings, now=NOW)
    assert ah.refresh_count == 0
    assert ah.list_offsets == []
    await sync_account(user, settings, now=NOW)
    assert ah.refresh_count == 1
    async with account_lock(user):
        pass


async def test_sync_gets_lock_released_while_waiting(
    ah: FakeAh, make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings)
    monkeypatch.setattr(lock_module, "LOCK_POLL_SECONDS", 0.01)
    holding = asyncio.Event()

    async def hold() -> None:
        async with account_lock(user):
            holding.set()
            await asyncio.sleep(0.2)

    holder = asyncio.create_task(hold())
    await holding.wait()
    result = await sync_account(user, settings, now=NOW)
    await holder
    assert result.new_receipts == len(ah.receipts)


async def test_account_lock_is_per_user(make_user: MakeUser) -> None:
    first, second = await make_user("lock-a"), await make_user("lock-b")
    async with account_lock(first):
        with pytest.raises(AccountBusy):
            async with account_lock(first):
                pass
        async with account_lock(second):
            pass
    async with account_lock(first):
        pass


async def test_optional_missing_sets_warning(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    line_count = 0
    for _, detail in ah.receipts:
        for product in detail["products"]:
            del product["indicators"]
            line_count += 1
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == len(ah.receipts)
    state = await account(user)
    assert state.last_sync_error is None
    assert state.last_sync_warning == f"receipt.gql.2: indicators missing on {line_count} lines"


async def test_personal_fields_are_never_stored(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    ah.receipts = recorded(3)
    for _, detail in ah.receipts:
        detail["memberId"] = "123456789"
        detail["bonusCardId"] = "2620000000000"
        detail["giftCards"] = {"balance": {"amount": 5}}
        detail["products"][0]["memberId"] = "123456789"
    # The second receipt (R0002) fails the strict check and goes to quarantine.
    del ah.receipts[1][1]["total"]
    user = await linked_user(make_user, settings)
    with pytest.raises(AHFormatError):
        await sync_account(user, settings, now=NOW)
    async with user_session(user) as s:
        receipts = (await s.execute(select(Receipt))).scalars().all()
        unparsed = (await s.execute(select(AhUnparsed))).scalars().all()
    stored = [json.dumps(row.raw) for row in receipts] + [json.dumps(row.raw) for row in unparsed]
    assert len(receipts) == 1 and len(unparsed) == 1
    for text in stored:
        assert "memberId" not in text
        assert "bonusCardId" not in text
        assert "giftCards" not in text
        assert "123456789" not in text


def test_without_personal_removes_keys_at_any_depth() -> None:
    value = {"memberId": "x", "a": [{"bonusCardId": "y", "b": 1}], "giftCards": None, "c": 2}
    assert receipts_module.without_personal(value) == {"a": [{"b": 1}], "c": 2}
    assert receipts_module.without_personal(None) is None


async def test_receipt_extras_stored(ah: FakeAh, make_user: MakeUser, settings: Settings) -> None:
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    row = (await stored_receipts(user))["R0003"]
    assert (row.store_type, row.ah_discount_total_cents, row.change_cents, row.vat_cents) == (
        "AH_REGULAR",
        183,
        None,
        422,
    )
    assert row.extras is not None
    assert row.extras["vat"] == [{"percentage": 9.0, "amount_cents": 422}]
    assert row.extras["payments"] == [
        {"method": "KOOPZEGELS", "amount_cents": 5200},
        {"method": "PINNEN", "amount_cents": 446},
    ]
    assert {"name": "MIJN AH MILES", "quantity": 20} in row.extras["promotions"]


async def test_recent_hq_ids_are_the_last_180_days(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    receipts = [parse_receipt(CURRENT_RECEIPT_FORMAT, *pair)[0] for pair in ah.receipts]
    newest = max(receipt.purchased_at for receipt in receipts)
    now = newest + timedelta(days=1)
    expected = {
        line.hq_id
        for receipt in receipts
        if receipt.purchased_at >= now - timedelta(days=180)
        for line in receipt.lines
    }
    async with user_session(user) as session:
        found = await receipts_module.recent_hq_ids(session, user, now)
    assert found == expected
    assert found != {line.hq_id for receipt in receipts for line in receipt.lines}


async def test_sync_refreshes_recently_bought_products(
    ah: FakeAh, make_user: MakeUser, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    calls: list[tuple[set[int], set[int]]] = []

    async def fake_resolve(
        session: Any, client: Any, user_id: UUID, hq_ids: Any, now: datetime, *, recent: Any
    ) -> ResolveStats:
        calls.append((set(hq_ids), set(recent)))
        return ResolveStats(0, 0, 0, 0)

    async def recent(session: Any, user_id: UUID, now: datetime) -> set[int]:
        return {1, 2}

    monkeypatch.setattr(receipts_module, "recent_hq_ids", recent)
    monkeypatch.setattr(receipts_module, "resolve_products", fake_resolve)
    await sync_account(user, settings, now=NOW)
    assert calls == [({1, 2}, {1, 2})]


async def test_receipt_without_products_is_stored_and_sync_continues(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    item = {"id": "E0001", "dateTime": "2026-11-20T10:00:00+01:00", "totalAmount": {"amount": 0}}
    detail = {
        "id": "E0001",
        "products": None,
        "discounts": None,
        "stamps": None,
        "total": {"amount": 0},
        "address": None,
        "storeType": None,
        "coupons": None,
        "discountTotal": None,
        "promotions": None,
        "payments": None,
        "vat": None,
        "change": None,
    }
    ah.receipts = [(item, detail), *recorded(2)]
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 3
    row = (await stored_receipts(user))["E0001"]
    assert row.total_cents == 0
    assert row.reconcile_diff_cents == 0
    state = await account(user)
    assert state.last_sync_error is None
    assert state.last_sync_warning is None


async def test_discounts_without_lines_warns(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    ah.receipts = recorded(1)
    ah.receipts[0][1]["products"] = []
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    row = (await stored_receipts(user))["R0001"]
    async with user_session(user) as s:
        discounts = (await s.execute(select(ReceiptDiscount))).scalars().all()
    assert row.total_cents == 2563
    assert len(discounts) > 0
    state = await account(user)
    assert state.last_sync_warning == "receipt R0001: discounts without lines"


async def test_sync_searches_categories_for_unknown_products(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    ah.receipts = recorded(1)
    user = await linked_user(make_user, settings)
    await sync_account(user, settings, now=NOW)
    names = {line.name for line in parse_receipt(CURRENT_RECEIPT_FORMAT, *ah.receipts[0])[0].lines}
    # No line resolves in the fake, so each receipt text is searched once, up to the limit.
    assert len(ah.searches) == min(len(names), estimates_module.MAX_SEARCHES)
    assert set(ah.searches) <= names
    async with user_session(user) as s:
        suggestions = (await s.execute(select(HqSuggestion))).scalars().all()
    assert len(suggestions) == len(ah.searches)
    assert all(row.taxonomy_id is None and row.searched_at == NOW for row in suggestions)

    ah.searches.clear()
    await sync_account(user, settings, now=NOW + timedelta(days=1))
    assert ah.searches == []


async def test_failed_category_search_only_warns(
    ah: FakeAh, make_user: MakeUser, settings: Settings
) -> None:
    ah.receipts = recorded(1)
    ah.search_status = 400
    user = await linked_user(make_user, settings)
    result = await sync_account(user, settings, now=NOW)
    assert result.new_receipts == 1
    state = await account(user)
    assert state.last_sync_error is None
    assert state.last_sync_warning is not None
    assert state.last_sync_warning.startswith(receipts_module.CATEGORY_SEARCH_STOPPED)
