"""Shopping habits through the API: scope, excluded receipts and use-by products."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from test_api_data import _household, _line, _new_id, _product, _receipt, _user_id

from bonnetje.insights.habits import use_by_products

# A Sunday in the past, so the window does not depend on today.
END = datetime(2026, 6, 28, 15, tzinfo=UTC)
PARAMS = {"scope": "me", "date": "2026-06-28"}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _item(owner: asyncpg.Connection, top: str, leaf: str) -> int:
    hq_id, webshop_id = await _product(owner, [(_new_id(), top), (_new_id(), leaf)], title=leaf)
    await owner.execute(
        "update product set ah_format = 'product.gql.2', raw = $2::jsonb where webshop_id = $1",
        webshop_id,
        json.dumps({"tradeItem": {"storage": {"instructions": ["Koel bewaren"]}}}),
    )
    return hq_id


async def _use_by(owner: asyncpg.Connection, hq_id: int) -> None:
    raw = {"tradeItem": {"storage": {"instructions": ["Te gebruiken tot: zie verpakking"]}}}
    await owner.execute(
        "update product set raw = $2::jsonb"
        " where webshop_id = (select webshop_id from hq_product where hq_id = $1)",
        hq_id,
        json.dumps(raw),
    )


async def _shop(
    owner: asyncpg.Connection, user: UUID, at: datetime, total: int, *hq_ids: int
) -> int:
    receipt = await _receipt(owner, user, at, total=total)
    for number, hq_id in enumerate(hq_ids, start=1):
        await _line(owner, receipt, user, hq_id, line_no=number, amount=total // len(hq_ids))
    return receipt


async def _big_shops_with_follow_ups(owner: asyncpg.Connection, user: UUID) -> None:
    pasta = await _item(owner, "Pasta, rijst", "Spaghetti")
    skyr = await _item(owner, "Zuivel, eieren", "Skyr met smaak")
    chicken = await _item(owner, "Vlees", "Kipfilet")
    await _use_by(owner, chicken)
    for week in range(12):
        sunday = END - timedelta(days=7 * week + 7)
        await _shop(owner, user, sunday, 6000, pasta)
        if week < 6:
            await _shop(owner, user, sunday + timedelta(hours=25), 1200, skyr, chicken)
    # An excluded big shop with its own follow-up counts nowhere.
    excluded = await _shop(owner, user, END - timedelta(days=3), 9000, pasta)
    await owner.execute("update receipt set excluded = true where id = $1", excluded)
    await _shop(owner, user, END - timedelta(days=3) + timedelta(hours=20), 1400, skyr)
    # Ordinary trips on Wednesdays, so there are enough trips for the big-shop amount.
    for week in range(35):
        await _shop(owner, user, END - timedelta(days=7 * week + 4), 2000)


async def test_habits_of_my_receipts(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    await _big_shops_with_follow_ups(owner, await _user_id(api_client))
    response = await api_client.get("/api/habits", params=PARAMS)
    assert response.status_code == 200
    found = response.json()
    assert (found["window_from"], found["window_to"]) == ("2025-06-29", "2026-06-28")
    assert found["trips"] == 54
    assert (found["big_shop_cents"], found["small_trip_cents"]) == (6000, 1500)
    follow_ups = found["follow_ups"]
    assert (follow_ups["big_shops"], follow_ups["followed"]) == (12, 6)
    assert follow_ups["average_cents"] == 1200
    # Chicken has a use-by date, so only skyr is worth adding to the big-shop list.
    assert [(i["name"], i["trips"]) for i in follow_ups["items"]] == [("Skyr met smaak", 6)]
    small = found["small_trips"]
    assert (small["trips"], small["spent_cents"]) == (7, 6 * 1200 + 1400)


async def test_household_habits_count_every_member(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    a, b = await _user_id(anna), await _user_id(ben)
    household = await _household(owner, a, b)
    milk = await _item(owner, "Zuivel, eieren", "Halfvolle melk")
    for n in range(10):
        total = 500 if n < 5 else 1000
        await _shop(owner, a, END - timedelta(days=4 * n), total, milk)
        await _shop(owner, b, END - timedelta(days=4 * n + 2), total, milk)
        await _shop(owner, a, END - timedelta(days=4 * n + 1), 3000)
        await _shop(owner, b, END - timedelta(days=4 * n + 3), 3000)

    mine = (await anna.get("/api/habits", params=PARAMS)).json()
    ours = (
        await anna.get("/api/habits", params={**PARAMS, "scope": f"household:{household}"})
    ).json()
    assert (mine["trips"], ours["trips"]) == (20, 40)
    [staple] = ours["staples"]
    assert (staple["name"], staple["trips"], staple["days_apart"]) == ("Halfvolle melk", 20, 2)
    assert mine["staples"] == []


async def test_habits_of_others_and_bad_days(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    household = await _household(owner, await _user_id(anna))
    await _shop(owner, await _user_id(anna), END, 5000)
    other = await ben.get("/api/habits", params={**PARAMS, "scope": f"household:{household}"})
    assert other.status_code == 404
    assert (await ben.get("/api/habits", params=PARAMS)).json()["trips"] == 0
    bad = await ben.get("/api/habits", params={**PARAMS, "date": "2026-02-30"})
    assert bad.status_code == 422
    # Without a day, the year up to today.
    assert (await ben.get("/api/habits", params={"scope": "me"})).status_code == 200


async def test_use_by_is_found_in_the_database(owner: asyncpg.Connection, owner_url: str) -> None:
    """Only products whose storage instructions name a use-by date are found, any case."""
    plain = await _item(owner, "Pasta, rijst", "Spaghetti")
    dated = await _item(owner, "Vlees", "Kipfilet")
    await _use_by(owner, dated)
    other = await _item(owner, "Vlees", "Gehakt")
    await owner.execute(
        "update product set raw = $2::jsonb"
        " where webshop_id = (select webshop_id from hq_product where hq_id = $1)",
        other,
        json.dumps({"tradeItem": {"storage": {"instructions": 5}}}),
    )
    rows = await owner.fetch(
        "select hq_id, webshop_id from hq_product where hq_id = any($1::bigint[])",
        [plain, dated, other],
    )
    ids: dict[int, int] = {row["hq_id"]: row["webshop_id"] for row in rows}
    engine = create_async_engine(owner_url)
    try:
        async with AsyncSession(engine) as session:
            found = await use_by_products(session, set(ids.values()) | {999999999})
            assert await use_by_products(session, set()) == set()
    finally:
        await engine.dispose()
    assert found == {ids[dated]}
