"""Fetching staples again during the sync, so their current offers are known."""

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import pytest
import respx
from cryptography.fernet import Fernet
from sqlalchemy import text
from test_products import NOW, Ah, MakeUser, first_hq_ids, run
from test_sync import FakeAh, account, linked_user, recorded, stored_receipts

from bonnetje.ah.client import AHClient, AHError, RateLimiter
from bonnetje.ah.formats import CURRENT_PRODUCT_FORMAT, product_parsed_with
from bonnetje.ah.parse import AHFormatError
from bonnetje.config import Settings, get_settings
from bonnetje.db.engine import _sessionmaker, user_session
from bonnetje.product_facts import personal_offer
from bonnetje.sync import receipts as receipts_module
from bonnetje.sync import staples
from bonnetje.sync.products import HqMismatchError
from bonnetje.sync.staples import STAPLE_REFRESH, refresh_staple_offers, stale_staples

Owner = Callable[..., Awaitable[list[Any]]]


@pytest.fixture(autouse=True)
async def app_db(app_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point user_session at the database as the app role."""
    monkeypatch.setenv("BONNETJE_DATABASE_URL", app_url)
    get_settings.cache_clear()
    _sessionmaker.cache_clear()
    yield
    await _sessionmaker().kw["bind"].dispose()
    _sessionmaker.cache_clear()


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


@pytest.fixture(autouse=True)
async def clean_shared_tables(owner: Owner) -> None:
    await owner("truncate hq_product, product, taxonomy, product_taxonomy, ah_unparsed cascade")


@pytest.fixture
def client() -> AHClient:
    settings = Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )
    return AHClient(settings, access_token="t", limiter=RateLimiter(10000))


@pytest.fixture
def ah() -> Iterator[Ah]:
    with respx.mock(assert_all_called=False) as router:
        yield Ah(router)


async def _buy_on_three_days(owner: Owner, user: UUID, hq_ids: list[int]) -> None:
    for days_ago in (90, 30, 3):
        [row] = await owner(
            "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
            " values ($1, $2, $3, 100) returning id",
            user,
            f"r-{secrets.token_hex(8)}",
            NOW - timedelta(days=days_ago),
        )
        for line_no, hq_id in enumerate(hq_ids, start=1):
            await owner(
                "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
                " amount_cents) values ($1, $2, $3, $4, 'X', 1, 100)",
                row["id"],
                user,
                line_no,
                hq_id,
            )


async def _age(owner: Owner, fetched_at: datetime, user: UUID | None = None) -> None:
    """Set when every product was fetched, and when each user (or one) last checked it."""
    await owner("update product set fetched_at = $1", fetched_at)
    await owner(
        "update personal_check set checked_at = $1 where $2::uuid is null or user_id = $2",
        fetched_at,
        user,
    )


async def _refresh(client: AHClient, user: UUID) -> Any:
    async with user_session(user) as session:
        return await refresh_staple_offers(session, client, user, NOW)


async def _setup(
    client: AHClient, make_user: MakeUser, owner: Owner, count: int
) -> tuple[UUID, list[int]]:
    user = await make_user("a")
    hq_ids = first_hq_ids(count)
    await run(client, user, hq_ids)
    await _buy_on_three_days(owner, user, hq_ids)
    return user, hq_ids


async def test_staples_fetched_a_day_ago_are_fetched_again_25_per_request(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 20)
    await _age(owner, NOW - timedelta(days=1))
    before = ah.product_requests

    stats = await _refresh(client, user)

    assert stats.fetched == len(hq_ids)
    assert stats.requests == ah.product_requests - before == 1
    assert ah.convert_requests == 1
    rows = await owner("select count(*) as n from product where fetched_at = $1", NOW)
    assert rows[0]["n"] == len(hq_ids)
    # Now fresh: a second sync the same day sends nothing.
    assert (await _refresh(client, user)).requests == 0


async def test_staples_fetched_today_or_bought_rarely_are_left_alone(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 3)
    await _age(owner, NOW - STAPLE_REFRESH + timedelta(minutes=5))
    assert (await _refresh(client, user)).requests == 0

    rare = first_hq_ids(5)[3:]
    await run(client, user, rare)
    await _age(owner, NOW - timedelta(days=2))
    async with user_session(user) as session:
        stale = await stale_staples(session, user, NOW)
    rows = await owner("select webshop_id from hq_product where hq_id = any($1::bigint[])", hq_ids)
    assert sorted(stale) == sorted(row["webshop_id"] for row in rows)


async def test_a_staple_in_an_older_format_is_due_even_when_checked_today(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 3)
    await _age(owner, NOW - timedelta(minutes=5))
    async with user_session(user) as session:
        assert await stale_staples(session, user, NOW) == []
    [old] = await owner(
        "update product set ah_format = 'product.gql.1' where webshop_id ="
        " (select min(webshop_id) from product) returning webshop_id"
    )
    async with user_session(user) as session:
        assert await stale_staples(session, user, NOW) == [old["webshop_id"]]
    assert (await _refresh(client, user)).fetched == 1
    rows = await owner("select ah_format from product where webshop_id = $1", old["webshop_id"])
    assert rows[0]["ah_format"] == CURRENT_PRODUCT_FORMAT


async def test_a_gone_staple_in_an_older_format_waits_like_any_gone_staple(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 3)
    ids = await _staple_ids(owner, hq_ids)
    await _age(owner, NOW - timedelta(days=2))
    # A check that stored nothing: the product is older than the check.
    await owner(
        "update product set fetched_at = $1, ah_format = 'product.gql.1' where webshop_id = $2",
        NOW - timedelta(days=4),
        ids[0],
    )
    async with user_session(user) as session:
        assert ids[0] not in await stale_staples(session, user, NOW)
    await owner(
        "update personal_check set checked_at = $1 where webshop_id = $2",
        NOW - timedelta(days=8),
        ids[0],
    )
    async with user_session(user) as session:
        assert ids[0] in await stale_staples(session, user, NOW)


async def test_at_most_max_staples_per_sync_oldest_first(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 4)
    monkeypatch.setattr(staples, "MAX_STAPLES", 2)
    await _age(owner, NOW - timedelta(days=2))
    oldest = await owner(
        "update personal_check set checked_at = $1 where webshop_id in"
        " (select webshop_id from product order by webshop_id desc limit 2) returning webshop_id",
        NOW - timedelta(days=5),
    )
    async with user_session(user) as session:
        stale = await stale_staples(session, user, NOW)
    assert sorted(stale) == sorted(row["webshop_id"] for row in oldest)
    assert (await _refresh(client, user)).fetched == 2


async def test_household_staples_count_for_each_member(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    alice, hq_ids = await _setup(client, make_user, owner, 2)
    bob = await make_user("b")
    [household] = await owner(
        "insert into household (name, created_by) values ('Thuis', $1) returning id", alice
    )
    for member in (alice, bob):
        await owner(
            "insert into household_member (household_id, user_id, role) values ($1, $2, 'owner')",
            household["id"],
            member,
        )
    await _age(owner, NOW - timedelta(days=1))
    assert (await _refresh(client, bob)).fetched == len(hq_ids)


async def test_each_member_gets_their_own_offers_refreshed(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    alice, hq_ids = await _setup(client, make_user, owner, 2)
    bob = await make_user("b")
    [household] = await owner(
        "insert into household (name, created_by) values ('Thuis', $1) returning id", alice
    )
    for member in (alice, bob):
        await owner(
            "insert into household_member (household_id, user_id, role) values ($1, $2, 'owner')",
            household["id"],
            member,
        )
    await _age(owner, NOW - timedelta(days=1))
    assert (await _refresh(client, alice)).fetched == len(hq_ids)
    # Alice's fetch made the products fresh for everyone, but Bob never fetched them.
    assert (await _refresh(client, bob)).fetched == len(hq_ids)
    assert (await _refresh(client, bob)).requests == 0


async def _staple_ids(owner: Owner, hq_ids: list[int]) -> list[int]:
    rows = await owner(
        "select webshop_id from hq_product where hq_id = any($1::bigint[]) order by webshop_id",
        hq_ids,
    )
    return [row["webshop_id"] for row in rows]


async def test_an_offer_that_ended_stops_counting(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 6)
    plain = [
        i
        for i in await _staple_ids(owner, hq_ids)
        if not (await owner("select 1 from personal_price where webshop_id = $1", i))
    ]
    assert len(plain) >= 2
    webshop_id, other = plain[:2]
    await owner(
        "insert into personal_price (user_id, webshop_id, observed_at, now_cents, offer)"
        ' values ($1, $2, $3, 99, \'{"title": "Premium"}\')',
        user,
        webshop_id,
        NOW - timedelta(days=1),
    )
    await _age(owner, NOW - timedelta(days=1))
    await _refresh(client, user)
    rows = await owner(
        "select offer from personal_price where user_id = $1 and webshop_id = $2"
        " order by observed_at desc limit 1",
        user,
        webshop_id,
    )
    assert rows[0]["offer"] is None
    async with user_session(user) as session:
        assert await personal_offer(session, user, webshop_id) is None
    # A product that had no own offer gets no row.
    count = await owner("select count(*) as n from personal_price where webshop_id = $1", other)
    assert count[0]["n"] == 0


async def test_quarantined_and_gone_staples_do_not_take_slots(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 6)
    ids = await _staple_ids(owner, hq_ids)
    quarantined, gone, live = ids[:2], ids[2:4], ids[4:]
    monkeypatch.setattr(staples, "MAX_STAPLES", 2)
    await _age(owner, NOW - timedelta(days=2))
    for webshop_id in quarantined:
        await owner(
            "insert into ah_unparsed (user_id, kind, ah_id, ah_format, parsed_with)"
            " values ($1, 'product', $2, $3, $4)",
            user,
            str(webshop_id),
            CURRENT_PRODUCT_FORMAT,
            product_parsed_with(CURRENT_PRODUCT_FORMAT),
        )
    # A check that stored nothing: the product is older than the check.
    await owner(
        "update product set fetched_at = $1 where webshop_id = any($2::bigint[])",
        NOW - timedelta(days=9),
        gone,
    )
    await owner(
        "update personal_check set checked_at = $1 where webshop_id = any($2::bigint[])",
        NOW - timedelta(days=3),
        live,
    )
    async with user_session(user) as session:
        assert sorted(await stale_staples(session, user, NOW)) == sorted(live)
    # Gone products come back only after GONE_REFRESH, and then compete by age.
    await owner(
        "update personal_check set checked_at = $1 where webshop_id = any($2::bigint[])",
        NOW - timedelta(days=8),
        gone,
    )
    async with user_session(user) as session:
        assert sorted(await stale_staples(session, user, NOW)) == sorted(gone)


@pytest.fixture
def fake_ah() -> Iterator[FakeAh]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeAh(router)


@pytest.mark.parametrize(
    "error",
    [
        AHError("AH answered 503"),
        HqMismatchError("product.gql.2", "hqId", "mismatch"),
    ],
)
async def test_a_failed_offer_refresh_only_warns(
    fake_ah: FakeAh, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def fail(*_: object) -> None:
        raise error

    monkeypatch.setattr(receipts_module, "refresh_staple_offers", fail)
    fake_ah.receipts = recorded(1)
    settings = get_settings()
    user = await linked_user(make_user, settings)
    result = await receipts_module.sync_account(user, settings, now=NOW)
    assert result.new_receipts == 1
    state = await account(user)
    assert state.last_sync_error is None
    assert state.last_sync_warning is not None
    assert receipts_module.OFFER_REFRESH_STOPPED in state.last_sync_warning


async def test_a_failed_offer_refresh_keeps_the_rest_of_the_sync(
    fake_ah: FakeAh, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(session: Any, *_: object) -> None:
        await session.execute(text("update ah_account set last_sync_warning = 'half done'"))
        raise AHFormatError("product.gql.2", "p0", "bad")

    monkeypatch.setattr(receipts_module, "refresh_staple_offers", fail)
    fake_ah.receipts = recorded(1)
    settings = get_settings()
    user = await linked_user(make_user, settings)
    await receipts_module.sync_account(user, settings, now=NOW)
    state = await account(user)
    assert state.last_sync_at == NOW
    assert state.last_sync_error is None
    assert state.last_sync_warning is not None
    assert "half done" not in state.last_sync_warning
    assert len(await stored_receipts(user)) == 1


async def test_a_batch_with_mismatching_products_does_not_block_the_others(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 10)
    ids = await _staple_ids(owner, hq_ids)
    bad, good = ids[:4], ids[4:]
    await _age(owner, NOW - timedelta(days=1))
    for webshop_id in bad:
        ah.products[webshop_id]["hqId"] = 1

    stats = await _refresh(client, user)

    assert (stats.fetched, stats.hq_mismatch) == (len(good), len(bad))
    fetched = await owner("select webshop_id from product where fetched_at = $1", NOW)
    assert sorted(row["webshop_id"] for row in fetched) == good
    checked = await owner("select count(*) as n from personal_check where checked_at = $1", NOW)
    assert checked[0]["n"] == len(ids)
    # The next day only the good products are due; the bad ones are unlinked and not retried.
    async with user_session(user) as session:
        assert sorted(await stale_staples(session, user, NOW + timedelta(days=1))) == good
        later = await stale_staples(session, user, NOW + staples.GONE_REFRESH + timedelta(hours=1))
    assert sorted(later) == good


async def test_a_batch_with_invalid_products_is_quarantined_per_product(
    client: AHClient, ah: Ah, make_user: MakeUser, owner: Owner
) -> None:
    user, hq_ids = await _setup(client, make_user, owner, 10)
    ids = await _staple_ids(owner, hq_ids)
    bad, good = ids[:4], ids[4:]
    await _age(owner, NOW - timedelta(days=1))
    for webshop_id in bad:
        ah.products[webshop_id]["title"] = None

    stats = await _refresh(client, user)

    assert stats.fetched == len(good)
    rows = await owner("select ah_id from ah_unparsed where user_id = $1", user)
    assert sorted(int(row["ah_id"]) for row in rows) == bad
    async with user_session(user) as session:
        assert sorted(await stale_staples(session, user, NOW + timedelta(days=1))) == good
