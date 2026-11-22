"""The product list: search, category and group filters, sorting, paging and scopes."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import (
    _group,
    _household,
    _line,
    _new_id,
    _path,
    _product,
    _receipt,
    _user_id,
)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _products(client: httpx.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/products", params={"scope": "me", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _titles(body: dict[str, Any]) -> list[str | None]:
    return [item["title"] for item in body["items"]]


async def _buy(
    owner: asyncpg.Connection,
    user_id: Any,
    hq_id: int,
    at: datetime,
    *,
    amount: int = 199,
    share: int = 0,
    name: str = "AH MELK",
    quantity: float = 1.0,
) -> int:
    receipt_id = await _receipt(owner, user_id, at)
    await _line(
        owner, receipt_id, user_id, hq_id, amount=amount, share=share, name=name, quantity=quantity
    )
    return receipt_id


async def test_lists_products_with_totals(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    milk_hq, milk_id = await _product(owner, _path(), "AH Halfvolle melk")
    cheese_hq, cheese_id = await _product(owner, _path(), "AH Kaas")
    await _buy(owner, user_id, milk_hq, datetime(2026, 11, 2, 9, tzinfo=UTC), amount=199)
    await _buy(
        owner,
        user_id,
        milk_hq,
        datetime(2026, 11, 14, 15, 32, tzinfo=UTC),
        amount=398,
        share=-100,
        quantity=2,
    )
    await _buy(owner, user_id, cheese_hq, datetime(2026, 11, 3, 9, tzinfo=UTC), amount=450)

    body = await _products(api_client)

    assert body["total"] == 2
    milk, cheese = body["items"]
    assert milk == {
        "webshop_id": milk_id,
        "hq_id": milk_hq,
        "title": "AH Halfvolle melk",
        "name": "AH MELK",
        "brand": "AH",
        "sales_unit_size": "1 l",
        "image_url": "https://img.example/p.jpg",
        "spent_cents": 199 + 398 - 100,
        "times_bought": 2,
        "excluded_times": 0,
        "last_bought_at": milk["last_bought_at"],
        "shelf_price_cents": 199,
        "weighed": False,
        "category_estimated": False,
    }
    assert milk["last_bought_at"].startswith("2026-11-14T15:32:00")
    assert cheese["webshop_id"] == cheese_id
    assert cheese["spent_cents"] == 450


async def test_search_title_brand_and_receipt_text(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    creme_hq, creme_id = await _product(owner, _path(), "Crème fraîche")
    quark_hq, _ = await _product(owner, _path(), "Magere kwark")
    yoghurt_hq, yoghurt_id = await _product(owner, _path(), "Yoghurt naturel")
    await owner.execute("update product set brand = 'Campina' where webshop_id = $1", yoghurt_id)
    await _buy(owner, user_id, creme_hq, at, name="AH CREME FR")
    await _buy(owner, user_id, quark_hq, at, name="AH KWARK")
    await _buy(owner, user_id, yoghurt_hq, at, name="CAMP YOGH")

    assert _titles(await _products(api_client, q="CREME fraiche")) == ["Crème fraîche"]
    assert _titles(await _products(api_client, q="fraîche crème")) == ["Crème fraîche"]
    assert _titles(await _products(api_client, q="campina")) == ["Yoghurt naturel"]
    assert _titles(await _products(api_client, q="yogh")) == ["Yoghurt naturel"]
    assert _titles(await _products(api_client, q="kwark")) == ["Magere kwark"]
    assert _titles(await _products(api_client, q="kwark campina")) == []
    assert _titles(await _products(api_client, q="100%")) == []
    assert (await _products(api_client, q="creme"))["items"][0]["webshop_id"] == creme_id


async def test_search_keeps_totals_of_lines_that_do_not_match(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, _ = await _product(owner, _path(), "AH Halfvolle melk")
    await _buy(owner, user_id, hq_id, datetime(2026, 11, 2, 9, tzinfo=UTC), name="AH MELK HV")
    await _buy(owner, user_id, hq_id, datetime(2026, 11, 3, 9, tzinfo=UTC), name="MELK")

    [item] = (await _products(api_client, q="hv"))["items"]

    assert item["times_bought"] == 2
    assert item["spent_cents"] == 398


async def test_category_filter_includes_descendants(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    path = _path()
    milk_hq, _ = await _product(owner, path, "AH Halfvolle melk")
    other_hq, _ = await _product(owner, _path(), "AH Brood")
    await _buy(owner, user_id, milk_hq, at)
    await _buy(owner, user_id, other_hq, at)

    for node_id, _name in path:
        assert _titles(await _products(api_client, taxonomy_id=node_id)) == ["AH Halfvolle melk"]
    assert _titles(await _products(api_client, taxonomy_id=_new_id())) == []


async def test_category_filter_follows_taxonomy_override(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    milk_path, bread_path = _path(), _path()
    hq_id, _ = await _product(owner, milk_path, "AH Halfvolle melk")
    await _product(owner, bread_path, "AH Brood")
    await _buy(owner, user_id, hq_id, datetime(2026, 11, 2, 9, tzinfo=UTC))
    await owner.execute(
        "insert into line_override (user_id, hq_id, taxonomy_id) values ($1, $2, $3)",
        user_id,
        hq_id,
        bread_path[1][0],
    )

    assert _titles(await _products(api_client, taxonomy_id=bread_path[0][0])) == [
        "AH Halfvolle melk"
    ]
    assert _titles(await _products(api_client, taxonomy_id=milk_path[0][0])) == []


async def test_group_filter_matches_the_category_list(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    path = _path()
    milk_hq, _ = await _product(owner, path, "AH Halfvolle melk")
    sibling = [path[0], (_new_id(), "Yoghurt")]
    await owner.execute(
        "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)",
        sibling[1][0],
        sibling[1][1],
        path[0][0],
    )
    yoghurt_hq, yoghurt_id = _new_id(), _new_id()
    await owner.execute(
        "insert into product (webshop_id, hq_id, title) values ($1, $2, 'AH Yoghurt')",
        yoghurt_id,
        yoghurt_hq,
    )
    await owner.execute(
        "insert into product_taxonomy (webshop_id, taxonomy_id) values ($1, $2)",
        yoghurt_id,
        sibling[1][0],
    )
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id) values ($1, $2)", yoghurt_hq, yoghurt_id
    )
    unknown_hq = _new_id()
    await owner.execute("insert into hq_product (hq_id, webshop_id) values ($1, null)", unknown_hq)
    group_id = await _group(owner, user_id, "Melk", "#112233", [path[1][0]])
    await _buy(owner, user_id, milk_hq, at)
    await _buy(owner, user_id, yoghurt_hq, at)
    await _buy(owner, user_id, unknown_hq, at, name="STATIEGELD")

    assert _titles(await _products(api_client, group=f"group:{group_id}")) == ["AH Halfvolle melk"]
    assert _titles(await _products(api_client, group=f"ah:{path[0][0]}")) == ["AH Yoghurt"]
    unknown = await _products(api_client, group="unknown")
    assert [(item["hq_id"], item["name"]) for item in unknown["items"]] == [
        (unknown_hq, "STATIEGELD")
    ]
    # A group override moves the product out of its AH top level and into the group.
    await owner.execute(
        "insert into line_override (user_id, hq_id, category_group_id) values ($1, $2, $3)",
        user_id,
        yoghurt_hq,
        group_id,
    )
    assert _titles(await _products(api_client, group=f"group:{group_id}", sort="name")) == [
        "AH Halfvolle melk",
        "AH Yoghurt",
    ]
    assert _titles(await _products(api_client, group=f"ah:{path[0][0]}")) == []


async def test_unknown_products_carry_receipt_text(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id = _new_id()
    await owner.execute("insert into hq_product (hq_id, webshop_id) values ($1, null)", hq_id)
    unseen_hq = _new_id()
    await _buy(owner, user_id, hq_id, datetime(2026, 11, 2, 9, tzinfo=UTC), name="AH ZEEP")
    await _buy(owner, user_id, hq_id, datetime(2026, 11, 9, 9, tzinfo=UTC), name="AH ZEEP")
    await _buy(owner, user_id, unseen_hq, datetime(2026, 11, 9, 9, tzinfo=UTC), name="AH DOEK")

    body = await _products(api_client, sort="name")

    assert [(i["webshop_id"], i["hq_id"], i["name"], i["title"]) for i in body["items"]] == [
        (None, unseen_hq, "AH DOEK", None),
        (None, hq_id, "AH ZEEP", None),
    ]
    assert body["items"][1]["times_bought"] == 2
    assert _titles(await _products(api_client, q="zeep")) == [None]


async def test_sorting(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    user_id = await _user_id(api_client)
    apple_hq, _ = await _product(owner, _path(), "Appels")
    bread_hq, _ = await _product(owner, _path(), "brood")
    cheese_hq, _ = await _product(owner, _path(), "Kaas")
    # Appels: most often; Kaas: most spent; brood: bought last.
    for day in (1, 2, 3):
        await _buy(owner, user_id, apple_hq, datetime(2026, 11, day, 9, tzinfo=UTC), amount=100)
    await _buy(owner, user_id, cheese_hq, datetime(2026, 11, 4, 9, tzinfo=UTC), amount=900)
    await _buy(owner, user_id, bread_hq, datetime(2026, 11, 5, 9, tzinfo=UTC), amount=250)

    assert _titles(await _products(api_client)) == ["Kaas", "Appels", "brood"]
    assert _titles(await _products(api_client, sort="spent")) == ["Kaas", "Appels", "brood"]
    assert _titles(await _products(api_client, sort="times")) == ["Appels", "Kaas", "brood"]
    assert _titles(await _products(api_client, sort="last")) == ["brood", "Kaas", "Appels"]
    assert _titles(await _products(api_client, sort="name")) == ["Appels", "brood", "Kaas"]


async def test_period_and_paging(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    user_id = await _user_id(api_client)
    hq_ids = [(await _product(owner, _path(), f"Product {i}"))[0] for i in range(3)]
    for i, hq_id in enumerate(hq_ids):
        await _buy(
            owner, user_id, hq_id, datetime(2026, 11, 2, 9, tzinfo=UTC), amount=100 * (i + 1)
        )
    await _buy(owner, user_id, hq_ids[0], datetime(2026, 12, 2, 9, tzinfo=UTC), amount=1000)

    november = await _products(api_client, **{"from": "2026-11-01", "to": "2026-11-30"})
    assert _titles(november) == ["Product 2", "Product 1", "Product 0"]
    assert november["items"][2]["spent_cents"] == 100

    page = await _products(api_client, limit=2, offset=0)
    assert page["total"] == 3
    assert _titles(page) == ["Product 0", "Product 2"]
    assert _titles(await _products(api_client, limit=2, offset=2)) == ["Product 1"]


async def test_scope_isolation(make_api_client: ClientFactory, owner: asyncpg.Connection) -> None:
    viewer = await make_api_client("Viewer")
    partner = await make_api_client("Partner")
    stranger = await make_api_client("Stranger")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    stranger_id = await _user_id(stranger)
    household_id = await _household(owner, viewer_id, partner_id)
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    own_hq, _ = await _product(owner, _path(), "Own")
    shared_hq, _ = await _product(owner, _path(), "Partner's")
    secret_hq, _ = await _product(owner, _path(), "Secret")
    await _buy(owner, viewer_id, own_hq, at, amount=300)
    await _buy(owner, partner_id, shared_hq, at, amount=200)
    await _buy(owner, partner_id, own_hq, at, amount=100)
    await _buy(owner, stranger_id, secret_hq, at, amount=900)

    assert _titles(await _products(viewer)) == ["Own"]
    household = await _products(viewer, scope=f"household:{household_id}")
    assert _titles(household) == ["Own", "Partner's"]
    assert household["items"][0]["spent_cents"] == 400
    assert household["items"][0]["times_bought"] == 2
    response = await stranger.get("/api/products", params={"scope": f"household:{household_id}"})
    assert response.status_code == 404


async def test_bad_parameters_are_invalid_requests(api_client: httpx.AsyncClient) -> None:
    for params in (
        {"group": "nonsense"},
        {"group": "group:not-a-uuid"},
        {"sort": "price"},
        {"from": "2026-11-01"},
        {"from": "2026-11-30", "to": "2026-11-01"},
        {"limit": 0},
        {"offset": -1},
    ):
        response = await api_client.get("/api/products", params={"scope": "me", **params})
        assert response.status_code == 422, params
