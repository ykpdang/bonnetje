"""GET /api/catalogue/products: AH's whole range, with how often the scope bought each."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_alternatives import _cat, _id, _leaf
from test_api_data import _household, _line, _receipt, _user_id


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _list(client: httpx.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/catalogue/products", params={"scope": "me", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _titles(body: dict[str, Any]) -> list[str]:
    return [item["title"] for item in body["items"]]


async def _buy(owner: asyncpg.Connection, user_id: Any, hq_id: int, day: int = 2) -> None:
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, day, 9, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id)


async def test_lists_products_never_bought_with_prices(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    leaf = await _leaf(owner)
    _, webshop_id = await _cat(owner, leaf, "Crème fraîche", size="200 g", shelf=179)

    body = await _list(api_client, q="CREME fraiche", taxonomy_id=leaf)

    assert body["total"] == 1
    assert body["items"] == [
        {
            "webshop_id": webshop_id,
            "title": "Crème fraîche",
            "brand": "Merk",
            "sales_unit_size": "200 g",
            "image_url": "https://img/c",
            "shelf_cents": 179,
            "unit_price_cents": 199,
            "unit_price_unit": "l",
            "times_bought": 0,
        }
    ]


async def test_search_matches_title_and_brand_ignoring_accents(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    leaf = await _leaf(owner)
    await _cat(owner, leaf, "Magere kwark")
    await _cat(owner, leaf, "Yoghurt naturel")
    await owner.execute("update catalogue_product set brand = 'Cámpina' where title like 'Yog%'")

    assert _titles(await _list(api_client, q="kwark", taxonomy_id=leaf)) == ["Magere kwark"]
    assert _titles(await _list(api_client, q="campina", taxonomy_id=leaf)) == ["Yoghurt naturel"]
    assert _titles(await _list(api_client, q="kwark campina", taxonomy_id=leaf)) == []
    assert _titles(await _list(api_client, q="100%", taxonomy_id=leaf)) == []


async def test_category_filter_includes_descendants(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    leaf = await _leaf(owner)
    parent = await owner.fetchval("select parent_id from taxonomy where id = $1", leaf)
    other = await _leaf(owner, "Kaas")
    await _cat(owner, leaf, "Melk")
    await _cat(owner, other, "Brie")

    assert _titles(await _list(api_client, taxonomy_id=parent)) == ["Melk"]
    assert _titles(await _list(api_client, taxonomy_id=leaf)) == ["Melk"]
    assert (await _list(api_client, taxonomy_id=_id()))["total"] == 0


async def test_products_gone_from_the_range_are_left_out(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    leaf = await _leaf(owner)
    await _cat(owner, leaf, "Nog te koop")
    await _cat(owner, leaf, "Weg", gone=True)

    assert _titles(await _list(api_client, taxonomy_id=leaf)) == ["Nog te koop"]


async def test_sorts_by_name_or_price_per_unit_and_pages(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    leaf = await _leaf(owner)
    await _cat(owner, leaf, "Bravo", unit_price=500)
    await _cat(owner, leaf, "Charlie", unit_price=100)
    await _cat(owner, leaf, "Alfa", unit_price=None, unit=None)
    await _cat(owner, leaf, "Échte delta", unit_price=300)

    by_name = await _list(api_client, taxonomy_id=leaf)
    assert _titles(by_name) == ["Alfa", "Bravo", "Charlie", "Échte delta"]
    by_price = await _list(api_client, taxonomy_id=leaf, sort="price")
    assert _titles(by_price) == ["Charlie", "Échte delta", "Bravo", "Alfa"]
    page = await _list(api_client, taxonomy_id=leaf, limit=2, offset=1)
    assert page["total"] == 4
    assert _titles(page) == ["Bravo", "Charlie"]


async def test_times_bought_counts_the_scope_receipts_only(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    partner = await make_api_client("Partner")
    stranger = await make_api_client("Stranger")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    stranger_id = await _user_id(stranger)
    household_id = await _household(owner, viewer_id, partner_id)
    leaf = await _leaf(owner)
    own_hq, _ = await _cat(owner, leaf, "Mijn")
    never_hq, _ = await _cat(owner, leaf, "Niemand")
    assert own_hq is not None and never_hq is not None
    await _buy(owner, viewer_id, own_hq, 2)
    await _buy(owner, viewer_id, own_hq, 3)
    await _buy(owner, partner_id, own_hq, 4)
    await _buy(owner, stranger_id, never_hq, 5)
    receipt_id = await _receipt(owner, viewer_id, datetime(2026, 11, 6, 9, tzinfo=UTC))
    await _line(owner, receipt_id, viewer_id, own_hq)
    await owner.execute("update receipt set excluded = true where id = $1", receipt_id)

    def times(body: dict[str, Any]) -> dict[str, int]:
        return {item["title"]: item["times_bought"] for item in body["items"]}

    assert times(await _list(viewer, taxonomy_id=leaf)) == {"Mijn": 2, "Niemand": 0}
    household = await _list(viewer, taxonomy_id=leaf, scope=f"household:{household_id}")
    assert times(household) == {"Mijn": 3, "Niemand": 0}
    response = await stranger.get(
        "/api/catalogue/products", params={"scope": f"household:{household_id}"}
    )
    assert response.status_code == 404


async def test_a_line_is_matched_through_the_hq_product_too(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    leaf = await _leaf(owner)
    _, webshop_id = await _cat(owner, leaf, "Anders", store=False)
    other_hq = _id()
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $2, now())",
        other_hq,
        webshop_id,
    )
    await _buy(owner, user_id, other_hq)

    [item] = (await _list(api_client, taxonomy_id=leaf))["items"]

    assert item["times_bought"] == 1


async def test_bad_parameters_are_invalid_requests(api_client: httpx.AsyncClient) -> None:
    for params in ({"sort": "spent"}, {"limit": 0}, {"offset": -1}, {"taxonomy_id": 0}):
        response = await api_client.get("/api/catalogue/products", params={"scope": "me", **params})
        assert response.status_code == 422, params
