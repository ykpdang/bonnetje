"""Product facts on the product page, and estimated categories and suggestions in the API."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from ah_fixtures import load_ah_fixture
from conftest import ClientFactory
from test_api_data import _line, _new_id, _nodes, _path, _product, _receipt, _user_id

AT = datetime(2026, 11, 10, 12, tzinfo=UTC)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _bare_product(owner: asyncpg.Connection, title: str = "Valess Crispy sticks") -> tuple:
    """Insert a product without an AH category. Return (hq_id, webshop_id)."""
    return await _product(owner, [], title)


async def _estimate(
    owner: asyncpg.Connection, webshop_id: int, path: list[tuple[int, str]], source: str
) -> None:
    parent = None
    for node_id, name in path:
        await owner.execute(
            "insert into taxonomy (id, name, parent_id) values ($1, $2, $3) on conflict do nothing",
            node_id,
            name,
            parent,
        )
        parent = node_id
    await owner.execute(
        "insert into product_estimate (webshop_id, searched_at, taxonomy_id, source_webshop_id,"
        " source_title, score) values ($1, now(), $2, 593687, $3, 0.95)",
        webshop_id,
        parent,
        source,
    )


async def _buy(owner: asyncpg.Connection, user_id: UUID, hq_id: int, name: str = "X") -> None:
    receipt_id = await _receipt(owner, user_id, AT)
    await _line(owner, receipt_id, user_id, hq_id, name=name, amount=250)


async def _lines(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(
        "/api/lines", params={"scope": "me", "from": "2026-11-10", "to": "2026-11-10"}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_estimated_category_counts_and_is_marked(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _bare_product(owner)
    path = [(_new_id(), "Snacks"), (_new_id(), "Vegetarische snacks")]
    await _estimate(owner, webshop_id, path, "Valess Vega Crispy sticks 2-pack")
    await _buy(owner, user_id, hq_id)

    [line] = await _lines(api_client)
    assert line["category_path"] == _nodes(path)
    assert line["group"]["key"] == f"ah:{path[0][0]}"
    assert line["category_estimated"] is True

    products = (await api_client.get("/api/products", params={"scope": "me"})).json()
    assert products["items"][0]["category_estimated"] is True
    by_category = await api_client.get(
        "/api/products", params={"scope": "me", "taxonomy_id": path[0][0]}
    )
    assert [p["webshop_id"] for p in by_category.json()["items"]] == [webshop_id]
    unknown = await api_client.get("/api/products", params={"scope": "me", "group": "unknown"})
    assert unknown.json()["items"] == []

    nodes = {n["id"] for n in (await api_client.get("/api/taxonomy")).json()}
    assert {node_id for node_id, _ in path} <= nodes

    detail = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    assert detail["product"]["category_path"] == _nodes(path)
    assert detail["product"]["category_estimated"] is True
    assert detail["product"]["estimated_from"] == "Valess Vega Crispy sticks 2-pack"


async def test_a_fix_replaces_the_estimate(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _bare_product(owner)
    await _estimate(owner, webshop_id, [(_new_id(), "Snacks")], "Valess Vega")
    target = _path()
    await _product(owner, target, "Other")
    await _buy(owner, user_id, hq_id)

    response = await api_client.put(f"/api/overrides/{hq_id}", json={"taxonomy_id": target[1][0]})
    assert response.status_code == 200, response.text

    [line] = await _lines(api_client)
    assert line["category_path"] == _nodes(target[:2])
    assert line["category_estimated"] is False
    products = (await api_client.get("/api/products", params={"scope": "me"})).json()
    assert products["items"][0]["category_estimated"] is False
    detail = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    assert detail["product"]["category_path"] == _nodes(target[:2])
    assert detail["product"]["category_estimated"] is False
    assert detail["product"]["estimated_from"] is None


async def test_ah_category_wins_over_an_old_estimate(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    path = _path()
    hq_id, webshop_id = await _product(owner, path)
    await _estimate(owner, webshop_id, [(_new_id(), "Snacks")], "Iets anders")
    await _buy(owner, user_id, hq_id)
    [line] = await _lines(api_client)
    assert line["category_path"] == _nodes(path)
    assert line["category_estimated"] is False


async def _store_raw(
    owner: asyncpg.Connection,
    webshop_id: int,
    raw: dict[str, Any],
    fetched_at: datetime | None = None,
) -> None:
    fetched_at = fetched_at or datetime.now(UTC) - timedelta(days=3)
    await owner.execute(
        "update product set raw = $2::jsonb, ah_format = 'product.gql.2', was_cents = 279,"
        " now_cents = 279, unit_price_cents = 698, unit_price_unit = 'KG',"
        ' offer = \'{"description": "25% korting"}\'::jsonb, fetched_at = $3'
        " where webshop_id = $1",
        webshop_id,
        json.dumps(raw),
        fetched_at,
    )


async def test_product_page_facts_prices_and_own_offer(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client, other = await make_api_client("Buyer"), await make_api_client("Other")
    user_id, other_id = await _user_id(client), await _user_id(other)
    hq_id, webshop_id = await _product(owner, _path(), "AH Biologisch Broccoli")
    raw = load_ah_fixture("gql2/product_examples.json")["per-piece-premium-discount-466127"]
    await _store_raw(owner, webshop_id, raw)
    await _buy(owner, user_id, hq_id)
    await _buy(owner, other_id, hq_id)
    now = datetime.now(UTC)
    for who, cents, seen in (
        (user_id, 251, now - timedelta(days=1)),
        (user_id, 240, now - timedelta(days=20)),
        (other_id, 199, now),
    ):
        await owner.execute(
            "insert into personal_price (user_id, webshop_id, observed_at, now_cents, offer)"
            ' values ($1, $2, $3, $4, \'{"description": "10% korting"}\'::jsonb)',
            who,
            webshop_id,
            seen,
            cents,
        )

    body = (await client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()

    facts = body["facts"]
    assert facts["nutri_score"] == "A"
    assert facts["nutrition_basis"] == "100 g"
    assert facts["nutrients"][0] == {
        "code": "ENER-",
        "name": "Energie",
        "value": "112 kJ (27 kcal)",
    }
    assert facts["flags"] == ["organic", "vegan", "gluten_free", "lactose_free", "local"]
    assert facts["net_contents"] == [{"amount": 400.0, "unit": "g"}]
    assert facts["origin"] == ["Spanje", "Nederland"]
    assert facts["gtin"] == "08718907172820"
    assert facts["availability"] is None
    assert body["today"] == {
        "fetched_at": body["today"]["fetched_at"],
        "was_cents": 279,
        "now_cents": 279,
        "unit_price_cents": 698,
        "unit_price_unit": "kg",
        "offer": "25% korting",
    }
    assert body["personal_offer"]["now_cents"] == 251
    assert body["personal_offer"]["description"] == "10% korting"

    # Another member sees their own offer only.
    theirs = (await other.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    assert theirs["personal_offer"]["now_cents"] == 199


async def test_today_price_is_hidden_when_old_or_delisted(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    raw = load_ah_fixture("gql2/product_examples.json")["per-piece-premium-discount-466127"]
    now = datetime.now(UTC)
    shown = {}
    for name, fetched_at, extra in (
        ("fresh", now - timedelta(days=29), {}),
        ("old", now - timedelta(days=31), {}),
        ("delisted", now - timedelta(days=1), {"isDeactivated": True}),
    ):
        hq_id, webshop_id = await _product(owner, _path(), f"AH {name}")
        await _store_raw(owner, webshop_id, {**raw, **extra}, fetched_at)
        await _buy(owner, user_id, hq_id)
        body = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
        shown[name] = body["today"] is not None
    assert shown == {"fresh": True, "old": False, "delisted": False}


async def test_old_own_offer_is_left_out(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, _path(), "AH Broccoli")
    await _buy(owner, user_id, hq_id)
    await owner.execute(
        "insert into personal_price (user_id, webshop_id, observed_at, now_cents)"
        " values ($1, $2, now() - interval '8 days', 100)",
        user_id,
        webshop_id,
    )
    body = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    assert body["personal_offer"] is None


async def test_suggestions_for_visible_unknown_products(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client, stranger = await make_api_client("Buyer"), await make_api_client("Stranger")
    user_id = await _user_id(client)
    mine, resolved = _new_id(), _new_id()
    path = [(_new_id(), "Fruit"), (_new_id(), "Bananen")]
    await _estimate_nodes(owner, path)
    for hq_id in (mine, resolved):
        await owner.execute(
            "insert into hq_suggestion (hq_id, query, searched_at, taxonomy_id, source_webshop_id,"
            " source_title, score) values ($1, 'BANAAN', now(), $2, 197393, 'AH Bananen', 0.8)",
            hq_id,
            path[-1][0],
        )
        await _buy(owner, user_id, hq_id, "BANAAN")
    no_match = _new_id()
    await owner.execute(
        "insert into hq_suggestion (hq_id, query, searched_at) values ($1, 'X', now())", no_match
    )
    await _buy(owner, user_id, no_match, "X")
    _, webshop_id = await _product(owner, [], "AH Bananen los")
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id) values ($1, $2)", resolved, webshop_id
    )

    response = await client.get("/api/category-suggestions")
    assert response.status_code == 200, response.text
    assert response.json() == [
        {"hq_id": mine, "path": _nodes(path), "title": "AH Bananen", "score": 0.8}
    ]
    assert (await stranger.get("/api/category-suggestions")).json() == []


async def test_suggestions_for_products_without_category_or_estimate(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    path = [(_new_id(), "Fruit"), (_new_id(), "Kersen")]
    await _estimate_nodes(owner, path)
    loose_hq, loose = await _bare_product(owner, "AH Kersen")
    estimated_hq, estimated = await _bare_product(owner, "AH Ciabatta")
    for hq_id in (loose_hq, estimated_hq):
        await _buy(owner, user_id, hq_id)
    await owner.execute(
        "insert into product_estimate (webshop_id, searched_at, suggested_taxonomy_id,"
        " suggested_webshop_id, suggested_title, suggested_score)"
        " values ($1, now(), $2, 7, 'Hollandse kersen', 0.75)",
        loose,
        path[1][0],
    )
    await _estimate(owner, estimated, [(_new_id(), "Brood")], "AH Ciabatta")
    await owner.execute(
        "update product_estimate set suggested_taxonomy_id = $2 where webshop_id = $1",
        estimated,
        path[1][0],
    )

    body = (await api_client.get("/api/category-suggestions")).json()

    # A product with an estimate needs no suggestion.
    assert body == [
        {"hq_id": loose_hq, "path": _nodes(path), "title": "Hollandse kersen", "score": 0.75}
    ]
    # A suggestion never counts as the category.
    [line] = [x for x in await _lines(api_client) if x["hq_id"] == loose_hq]
    assert (line["group"]["key"], line["category_estimated"]) == ("unknown", False)


async def test_taxonomy_holds_the_categories_of_own_fixes(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    """A suggested category may be on no bought product's path; a fix to it still shows."""
    user_id = await _user_id(api_client)
    hq_id = _new_id()
    await _buy(owner, user_id, hq_id, "BANAAN")
    path = [(_new_id(), "Fruit"), (_new_id(), "Bananen")]
    await _estimate_nodes(owner, path)
    response = await api_client.put(f"/api/overrides/{hq_id}", json={"taxonomy_id": path[1][0]})
    assert response.status_code == 200, response.text
    nodes = {n["id"] for n in (await api_client.get("/api/taxonomy")).json()}
    assert {node_id for node_id, _ in path} <= nodes


async def _estimate_nodes(owner: asyncpg.Connection, path: list[tuple[int, str]]) -> None:
    parent = None
    for node_id, name in path:
        await owner.execute(
            "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)", node_id, name, parent
        )
        parent = node_id
