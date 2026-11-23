"""The pattern file for the public demo, built from one user's receipts."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from ah_fixtures import gql2_products
from test_api_data import _household, _line, _new_id, _path, _product

from bonnetje import cli
from bonnetje.db.engine import dispose_engine
from bonnetje.demo_profile import NoTrips, UnknownUser, build_profile
from bonnetje.periods import AMSTERDAM
from bonnetje.product_facts import product_facts

TODAY = date(2026, 11, 23)
MakeUser = Callable[[str], Awaitable[UUID]]


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


def _at(days_ago: int, hour: int) -> datetime:
    return datetime.combine(TODAY - timedelta(days=days_ago), time(hour, 15), AMSTERDAM)


@dataclass
class Seeded:
    """What was seeded, for the checks."""

    user: UUID
    other: UUID
    milk: int
    cheese: int
    cola: int
    milk_path: list[tuple[int, str]]
    cheese_path: list[tuple[int, str]]
    private: list[str] = field(default_factory=list)


async def _receipt(
    owner: asyncpg.Connection,
    user: UUID,
    days_ago: int,
    hour: int,
    private: list[str],
    *,
    excluded: bool = False,
    payments: list[str] | None = None,
) -> int:
    """Insert a receipt with an id, AH id and store no other value can contain by chance."""
    receipt_id = _new_id()
    ah_receipt_id = f"AHR{uuid4().hex}"
    store = f"AH Winkel {uuid4().hex[:8]}"
    extras = None
    if payments is not None:
        extras = json.dumps({"payments": [{"method": method, "amount_cents": 100} for method in payments]})
    await owner.execute(
        "insert into receipt (id, user_id, ah_receipt_id, purchased_at, total_cents, store, excluded, extras)"
        " values ($1, $2, $3, $4, 1000, $5, $6, $7::jsonb)",
        receipt_id,
        user,
        ah_receipt_id,
        _at(days_ago, hour),
        store,
        excluded,
        extras,
    )
    private.extend([str(receipt_id), ah_receipt_id, store])
    return receipt_id


async def _seed(owner: asyncpg.Connection, make_user: MakeUser) -> Seeded:
    """Seed a user with milk, weighed cheese, cola with a deposit and unknown lines, and a
    household member with a product of their own.
    """
    name, other_name = f"Pietje{uuid4().hex[:6]}", f"Klaasje{uuid4().hex[:6]}"
    user, other = await make_user(name), await make_user(other_name)
    private = [name, other_name, f"{name}@example.com", str(user), str(other)]
    display_names = await owner.fetch("select display_name from app_user where id = any($1::uuid[])", [user, other])
    private += [row["display_name"] for row in display_names]

    milk_path, cheese_path = _path(), _path()
    milk_hq, milk = await _product(owner, milk_path, title="Demo Halfvolle melk")
    cheese_hq, cheese = await _product(owner, cheese_path, title="Demo Jong belegen kaas")
    cola_hq, cola = await _product(owner, _path(), title="Demo Cola")
    raw = next(iter(gql2_products().values()))
    await owner.execute(
        "update product set raw = $2::jsonb, ah_format = 'product.gql.2' where webshop_id = $1", milk, json.dumps(raw)
    )
    await owner.execute(
        "insert into catalogue_product (webshop_id, title, nutri_score, last_seen_at) values ($1, 'x', 'B', now())",
        cheese,
    )

    async def receipt(days_ago: int, hour: int, **kwargs: Any) -> int:
        return await _receipt(owner, user, days_ago, hour, private, **kwargs)

    # Milk: 199 a piece, then 219 from 30 days ago; one of two bought with a 25% bonus.
    r100 = await receipt(100, 9)
    await _line(owner, r100, user, milk_hq, name="AH MELK", amount=199)
    r60 = await receipt(60, 18)
    await _line(owner, r60, user, milk_hq, name="AH MELK", quantity=2, unit_price=199, amount=398)
    r30 = await receipt(30, 18, payments=["PIN", "EMBALLAGE"])
    await _line(owner, r30, user, milk_hq, name="AH MELK", amount=219, share=-55, flag="B")
    r10 = await receipt(10, 12, payments=["PIN"])
    await _line(owner, r10, user, milk_hq, name="AH MELK", amount=219)
    await _line(owner, r10, user, _new_id(), line_no=2, name="ONBEKEND", amount=100)
    await owner.execute(
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity, amount_cents)"
        " values ($1, $2, 3, null, 'ZONDER HQ', 1, 50)",
        r10,
        user,
    )
    # Cheese by weight: 10.00 per kg, then 12.00 per kg.
    r50 = await receipt(50, 18)
    await _line(owner, r50, user, cheese_hq, name="KAAS", weight=0.45, unit="KG", unit_price=1000, amount=450)
    r20 = await receipt(20, 9, payments=["PIN"])
    await _line(owner, r20, user, cheese_hq, name="KAAS", weight=0.6, unit="KG", unit_price=1200, amount=720)
    # Cola with 15 cents deposit per bottle.
    r40 = await receipt(40, 18)
    await _line(owner, r40, user, cola_hq, name="COLA", quantity=2, unit_price=150, amount=300, deposit=30)
    # Excluded: none of it may count.
    r5 = await receipt(5, 3, excluded=True)
    await _line(owner, r5, user, milk_hq, name="AH MELK", amount=999)
    tag = f"tag{uuid4().hex[:8]}"
    await owner.execute("insert into receipt_tag (receipt_id, user_id, tag) values ($1, $2, $3)", r30, user, tag)
    member_id = f"member{uuid4().hex[:8]}"
    await owner.execute(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, member_id) values ($1, 'a', 'r', $2)",
        user,
        member_id,
    )
    private += [tag, member_id]

    # The household member buys milk later and a product of their own.
    household = await _household(owner, user, other)
    household_name = f"Huis {uuid4().hex[:8]}"
    await owner.execute("update household set name = $2 where id = $1", household, household_name)
    private += [str(household), household_name]
    secret_title = f"Geheim {uuid4().hex[:8]}"
    secret_hq, _ = await _product(owner, _path(), title=secret_title)
    private.append(secret_title)
    o3 = await _receipt(owner, other, 3, 20, private)
    await _line(owner, o3, other, milk_hq, name="AH MELK", amount=599)
    await _line(owner, o3, other, secret_hq, line_no=2, name="GEHEIM", amount=100)
    return Seeded(user, other, milk, cheese, cola, milk_path, cheese_path, private)


@pytest.fixture
async def seeded(app_db: None, owner: asyncpg.Connection, make_user: MakeUser) -> Seeded:
    return await _seed(owner, make_user)


def _product_of(profile: dict[str, Any], webshop_id: int) -> dict[str, Any]:
    [found] = [p for p in profile["products"] if p["webshop_id"] == webshop_id]
    return found


async def test_profile_has_the_pattern_shape(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)

    assert set(profile) == {
        "version",
        "history_days",
        "taxonomy",
        "products",
        "trips",
        "deposit_return_share",
        "unknown_line_share",
    }
    assert profile["version"] == 1
    assert profile["history_days"] == 100
    assert [p["webshop_id"] for p in profile["products"]] == sorted([seeded.milk, seeded.cheese, seeded.cola])
    assert [p["key"] for p in profile["products"]] == [1, 2, 3]
    for product in profile["products"]:
        assert set(product) == {
            "key",
            "webshop_id",
            "hq_id",
            "title",
            "name",
            "brand",
            "sales_unit_size",
            "image_url",
            "taxonomy_id",
            "weighed",
            "deposit_cents",
            "prices",
            "first_days_ago",
            "last_days_ago",
            "trip_share",
            "quantities",
            "weights",
            "bonus_share",
            "bonus_off",
            "facts",
        }
    assert set(profile["trips"]) == {"per_week", "weekday", "hour", "sizes"}
    json.dumps(profile)


async def test_milk_follows_its_receipts(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)
    milk = _product_of(profile, seeded.milk)

    assert milk["title"] == "Demo Halfvolle melk"
    assert milk["name"] == "AH MELK"
    assert milk["brand"] == "AH"
    assert milk["sales_unit_size"] == "1 l"
    assert milk["image_url"] == "https://img.example/p.jpg"
    assert milk["taxonomy_id"] == seeded.milk_path[-1][0]
    assert milk["weighed"] is False
    assert milk["deposit_cents"] == 0
    assert milk["prices"] == [[100, 199], [30, 219]]
    assert (milk["first_days_ago"], milk["last_days_ago"]) == (100, 10)
    # Receipts from 100 to 10 days ago: 100, 60, 50, 40, 30, 20 and 10; milk is on four.
    assert milk["trip_share"] == pytest.approx(4 / 7, abs=1e-3)
    assert milk["quantities"] == [[1, 0.75], [2, 0.25]]
    assert milk["weights"] == []
    assert milk["bonus_share"] == 0.25
    assert milk["bonus_off"] == pytest.approx(55 / 219, abs=1e-3)


async def test_facts_are_the_product_pages(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)

    raw = next(iter(gql2_products().values()))
    expected = product_facts("product.gql.2", raw)
    assert expected is not None
    assert _product_of(profile, seeded.milk)["facts"] == expected.model_dump(mode="json")
    assert _product_of(profile, seeded.cheese)["facts"]["nutri_score"] == "B"
    assert _product_of(profile, seeded.cola)["facts"] is None


async def test_weighed_and_deposit_products(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)
    cheese = _product_of(profile, seeded.cheese)
    cola = _product_of(profile, seeded.cola)

    assert cheese["weighed"] is True
    assert cheese["prices"] == [[50, 1000], [20, 1200]]
    assert cheese["weights"] == [0.45, 0.6]
    assert cheese["quantities"] == []
    assert (cheese["first_days_ago"], cheese["last_days_ago"]) == (50, 20)
    # Receipts from 50 to 20 days ago: 50, 40, 30 and 20.
    assert cheese["trip_share"] == 0.5
    assert cola["deposit_cents"] == 15
    assert cola["prices"] == [[40, 150]]
    assert cola["trip_share"] == 1
    assert cola["quantities"] == [[2, 1.0]]


async def test_trips_and_shares(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)
    trips = profile["trips"]

    assert len(trips["weekday"]) == 7
    assert len(trips["hour"]) == 24
    assert sum(trips["weekday"]) == pytest.approx(1, abs=1e-3)
    assert sum(trips["hour"]) == pytest.approx(1, abs=1e-3)
    # Seven trips: two at 9, one at 12, four at 18.
    assert trips["hour"][18] == pytest.approx(4 / 7, abs=1e-3)
    assert trips["hour"][3] == 0
    weekdays = [(TODAY - timedelta(days=d)).weekday() for d in (100, 60, 50, 40, 30, 20, 10)]
    for weekday in range(7):
        assert trips["weekday"][weekday] == pytest.approx(weekdays.count(weekday) / 7, abs=1e-3)
    assert trips["per_week"] == pytest.approx(7 * 7 / 101, abs=1e-3)
    assert trips["sizes"] == [1, 1, 1, 1, 1, 1, 3]
    # One of the three receipts with payment details has a deposit return.
    assert profile["deposit_return_share"] == pytest.approx(1 / 3, abs=1e-3)
    # Two of the nine counted lines have no known product.
    assert profile["unknown_line_share"] == pytest.approx(2 / 9, abs=1e-3)


async def test_taxonomy_holds_the_used_nodes_and_their_ancestors(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)

    by_id = {node["id"]: node for node in profile["taxonomy"]}
    used = {p["taxonomy_id"] for p in profile["products"]}
    expected = set()
    for product in profile["products"]:
        node: int | None = product["taxonomy_id"]
        while node is not None:
            expected.add(node)
            node = by_id[node]["parent_id"]
    assert set(by_id) == expected
    assert len(by_id) == 9
    assert used <= set(by_id)
    assert by_id[seeded.milk_path[0][0]] == {"id": seeded.milk_path[0][0], "name": "Zuivel, eieren", "parent_id": None}
    assert by_id[seeded.cheese_path[1][0]]["parent_id"] == seeded.cheese_path[0][0]


async def test_profile_holds_nothing_that_identifies_anyone(seeded: Seeded) -> None:
    profile = await build_profile(seeded.user, TODAY)

    text = json.dumps(profile, ensure_ascii=False)
    for secret in seeded.private:
        assert secret not in text, secret


async def test_unknown_user_is_refused(app_db: None) -> None:
    with pytest.raises(UnknownUser):
        await build_profile(uuid4(), TODAY)


async def test_user_without_receipts_is_refused(app_db: None, make_user: MakeUser) -> None:
    with pytest.raises(NoTrips):
        await build_profile(await make_user("empty"), TODAY)


async def test_cli_writes_the_profile(seeded: Seeded, tmp_path: Path) -> None:
    out = tmp_path / "pattern.json"
    await dispose_engine()

    assert await asyncio.to_thread(cli.main, ["demo-profile", str(seeded.user), "--out", str(out)]) == 0

    profile = json.loads(out.read_text(encoding="utf-8"))
    assert profile["version"] == 1
    assert {p["webshop_id"] for p in profile["products"]} == {seeded.milk, seeded.cheese, seeded.cola}


async def test_cli_prints_the_profile_without_out(seeded: Seeded, capsys: pytest.CaptureFixture[str]) -> None:
    await dispose_engine()

    assert await asyncio.to_thread(cli.main, ["demo-profile", str(seeded.user)]) == 0

    assert json.loads(capsys.readouterr().out)["version"] == 1


async def test_cli_refuses_an_unknown_user(app_db: None, capsys: pytest.CaptureFixture[str]) -> None:
    user = uuid4()

    assert await asyncio.to_thread(cli.main, ["demo-profile", str(user)]) == 1

    assert f"user {user} not found" in capsys.readouterr().err
