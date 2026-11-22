"""Lines, receipts, product purchases and the summary, read through the API."""

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import ClientFactory

Path = list[tuple[int, str]]


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _returning(owner: asyncpg.Connection, sql: str, *args: object) -> Any:
    value = await owner.fetchval(sql, *args)
    assert value is not None
    return value


def _new_id() -> int:
    return 10**12 + secrets.randbelow(10**12)


async def _user_id(client: httpx.AsyncClient) -> UUID:
    return UUID((await client.get("/api/me")).json()["id"])


async def _receipt(
    owner: asyncpg.Connection,
    user_id: UUID,
    at: datetime,
    *,
    total: int = 1000,
    store: str | None = "AH Centrum, Amsterdam",
    discount_total: int = 0,
    stamps: int = 0,
) -> int:
    return await _returning(
        owner,
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents,"
        " discount_total_cents, store, stamps_cents) values ($1, $2, $3, $4, $5, $6, $7)"
        " returning id",
        user_id,
        f"r-{uuid4()}",
        at,
        total,
        discount_total,
        store,
        stamps,
    )


async def _line(
    owner: asyncpg.Connection,
    receipt_id: int,
    user_id: UUID,
    hq_id: int,
    *,
    line_no: int = 1,
    name: str = "AH MELK",
    quantity: float = 1.0,
    weight: float | None = None,
    unit: str | None = None,
    unit_price: int | None = None,
    amount: int = 199,
    deposit: int = 0,
    flag: str | None = None,
    share: int = 0,
) -> int:
    return await _returning(
        owner,
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
        " weight_amount, weight_unit, unit_price_cents, amount_cents, deposit_cents,"
        " discount_flag, discount_share_cents)"
        " values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13) returning id",
        receipt_id,
        user_id,
        line_no,
        hq_id,
        name,
        quantity,
        weight,
        unit,
        unit_price,
        amount,
        deposit,
        flag,
        share,
    )


async def _product(
    owner: asyncpg.Connection, path: Path, title: str = "AH Halfvolle melk"
) -> tuple[int, int]:
    """Insert a product with its category path. Return (hq_id, webshop_id)."""
    parent: int | None = None
    for node_id, node_name in path:
        await owner.execute(
            "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)",
            node_id,
            node_name,
            parent,
        )
        parent = node_id
    hq_id, webshop_id = _new_id(), _new_id()
    await owner.execute(
        "insert into product (webshop_id, hq_id, title, brand, sales_unit_size, image_url)"
        " values ($1, $2, $3, 'AH', '1 l', 'https://img.example/p.jpg')",
        webshop_id,
        hq_id,
        title,
    )
    if parent is not None:
        await owner.execute(
            "insert into product_taxonomy (webshop_id, taxonomy_id) values ($1, $2)",
            webshop_id,
            parent,
        )
    await owner.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
        " values ($1, '1 l', '-infinity')",
        webshop_id,
    )
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $2, now())",
        hq_id,
        webshop_id,
    )
    return hq_id, webshop_id


async def _resize(owner: asyncpg.Connection, webshop_id: int, size: str, at: datetime) -> None:
    """Record that a product's size changed at a time."""
    await owner.execute(
        "update product_size set valid_to = $2 where webshop_id = $1 and valid_to is null",
        webshop_id,
        at,
    )
    await owner.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from) values ($1, $2, $3)",
        webshop_id,
        size,
        at,
    )
    await owner.execute(
        "update product set sales_unit_size = $2 where webshop_id = $1", webshop_id, size
    )


async def _group(
    owner: asyncpg.Connection, user_id: UUID, name: str, color: str, taxonomy_ids: list[int]
) -> UUID:
    group_id = await _returning(
        owner,
        "insert into category_group (user_id, name, color) values ($1, $2, $3) returning id",
        user_id,
        name,
        color,
    )
    for taxonomy_id in taxonomy_ids:
        await owner.execute(
            "insert into category_group_member (group_id, user_id, taxonomy_id)"
            " values ($1, $2, $3)",
            group_id,
            user_id,
            taxonomy_id,
        )
    return group_id


async def _household(owner: asyncpg.Connection, *user_ids: UUID) -> UUID:
    household_id = await _returning(
        owner,
        "insert into household (name, created_by) values ('Thuis', $1) returning id",
        user_ids[0],
    )
    for index, user_id in enumerate(user_ids):
        await owner.execute(
            "insert into household_member (household_id, user_id, role) values ($1, $2, $3)",
            household_id,
            user_id,
            "owner" if index == 0 else "member",
        )
    return household_id


def _path() -> Path:
    return [(_new_id(), "Zuivel, eieren"), (_new_id(), "Melk"), (_new_id(), "Halfvolle melk")]


def _nodes(path: Path) -> list[dict[str, object]]:
    return [{"id": node_id, "name": name} for node_id, name in path]


async def test_lines_have_group_and_path(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    path = _path()
    hq_id, webshop_id = await _product(owner, path)
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 21, 12, tzinfo=UTC))
    line_id = await _line(
        owner, receipt_id, user_id, hq_id, amount=199, share=-50, flag="B", unit_price=199
    )

    response = await api_client.get(
        "/api/lines", params={"scope": "me", "from": "2026-11-21", "to": "2026-11-21"}
    )
    assert response.status_code == 200
    [line] = response.json()
    assert line["id"] == line_id
    assert line["receipt_id"] == receipt_id
    assert line["user_id"] == str(user_id)
    assert line["purchased_at"] in ("2026-11-21T12:00:00Z", "2026-11-21T12:00:00+00:00")
    assert line["hq_id"] == hq_id
    assert line["webshop_id"] == webshop_id
    assert line["name"] == "AH MELK"
    assert line["title"] == "AH Halfvolle melk"
    assert line["image_url"] == "https://img.example/p.jpg"
    assert line["category_path"] == _nodes(path)
    assert line["group"] == {
        "key": f"ah:{path[0][0]}",
        "kind": "ah",
        "name": "Zuivel, eieren",
        "color": None,
        "rest": False,
    }
    assert line["drill_path"] == _nodes(path[1:])
    assert line["amount_cents"] == 199
    assert line["discount_share_cents"] == -50
    assert line["net_cents"] == line["amount_cents"] + line["discount_share_cents"] == 149
    assert line["discount_flag"] == "B"
    assert line["deposit_cents"] == 0
    assert line["sales_unit_size"] == "1 l"
    assert line["shelf_price_cents"] == 199
    assert line["price_per_unit_cents"] == 199
    assert line["price_unit"] == "l"


async def test_lines_respect_viewer_groups(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    buyer = await make_api_client("Buyer")
    viewer_id, buyer_id = await _user_id(viewer), await _user_id(buyer)
    household_id = await _household(owner, viewer_id, buyer_id)
    path = _path()
    hq_id, _ = await _product(owner, path)
    viewer_group = await _group(owner, viewer_id, "Ontbijt", "#112233", [path[1][0]])
    await _group(owner, buyer_id, "Drinken", "#445566", [path[0][0]])
    receipt_id = await _receipt(owner, buyer_id, datetime(2026, 11, 20, 9, tzinfo=UTC))
    await _line(owner, receipt_id, buyer_id, hq_id)
    params = {"from": "2026-11-20", "to": "2026-11-20"}

    response = await viewer.get(
        "/api/lines", params={**params, "scope": f"household:{household_id}"}
    )
    assert response.status_code == 200
    [line] = response.json()
    assert line["user_id"] == str(buyer_id)
    assert line["group"] == {
        "key": f"group:{viewer_group}",
        "kind": "group",
        "name": "Ontbijt",
        "color": "#112233",
        "rest": False,
    }
    assert line["drill_path"] == _nodes(path[1:])

    [own] = (await buyer.get("/api/lines", params={**params, "scope": "me"})).json()
    assert own["group"]["name"] == "Drinken"
    assert (await viewer.get("/api/lines", params={**params, "scope": "me"})).json() == []


async def test_lines_apply_viewer_override_and_rest(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    path = _path()
    hq_id, _ = await _product(owner, path)
    yoghurt = (_new_id(), "Yoghurt")
    await owner.execute(
        "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)", *yoghurt, path[0][0]
    )
    moved_hq, _ = await _product(owner, [(_new_id(), "Diversen")], title="AH Kwark")
    unresolved_hq = _new_id()
    group_id = await _group(owner, user_id, "Melk", "#abcdef", [path[1][0]])
    await owner.execute(
        "insert into line_override (user_id, hq_id, taxonomy_id) values ($1, $2, $3)",
        user_id,
        moved_hq,
        yoghurt[0],
    )
    await owner.execute(
        "insert into line_override (user_id, hq_id, category_group_id) values ($1, $2, $3)",
        user_id,
        unresolved_hq,
        group_id,
    )
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 19, 9, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id, line_no=1)
    await _line(owner, receipt_id, user_id, moved_hq, line_no=2, name="AH KWARK")
    await _line(owner, receipt_id, user_id, unresolved_hq, line_no=3, name="ONBEKEND")

    lines = (
        await api_client.get(
            "/api/lines", params={"scope": "me", "from": "2026-11-19", "to": "2026-11-19"}
        )
    ).json()
    assert [line["group"]["key"] for line in lines] == [
        f"group:{group_id}",
        f"ah:{path[0][0]}",
        f"group:{group_id}",
    ]
    assert lines[1]["group"]["rest"] is True
    assert lines[1]["category_path"] == _nodes([path[0], yoghurt])
    assert lines[1]["drill_path"] == _nodes([yoghurt])
    assert lines[2]["category_path"] == []
    assert lines[2]["drill_path"] == []


async def test_lines_range_inclusive_amsterdam(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    late_evening = await _receipt(owner, user_id, datetime(2026, 11, 30, 22, 30, tzinfo=UTC))
    next_day = await _receipt(owner, user_id, datetime(2026, 11, 30, 23, 30, tzinfo=UTC))
    await _line(owner, late_evening, user_id, _new_id())
    await _line(owner, next_day, user_id, _new_id())

    november = {"scope": "me", "from": "2026-11-01", "to": "2026-11-30"}
    lines = (await api_client.get("/api/lines", params=november)).json()
    assert [line["receipt_id"] for line in lines] == [late_evening]
    receipts = (await api_client.get("/api/receipts", params=november)).json()
    assert [receipt["id"] for receipt in receipts] == [late_evening]

    december = {"scope": "me", "from": "2026-12-01", "to": "2026-12-01"}
    lines = (await api_client.get("/api/lines", params=december)).json()
    assert [line["receipt_id"] for line in lines] == [next_day]


async def test_empty_user_gets_empty_lists(api_client: httpx.AsyncClient) -> None:
    params = {"scope": "me", "from": "2020-01-01", "to": "2026-12-31"}
    for path in ("/api/lines", "/api/receipts"):
        response = await api_client.get(path, params=params)
        assert response.status_code == 200
        assert response.json() == []
    response = await api_client.get("/api/summary", params={"scope": "me"})
    assert response.status_code == 200
    assert response.json() == {"first_purchase_at": None, "receipt_count": 0}


async def test_receipts_newest_first(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    older = await _receipt(owner, user_id, datetime(2026, 11, 2, 10, tzinfo=UTC), total=500)
    newer = await _receipt(
        owner,
        user_id,
        datetime(2026, 11, 9, 10, tzinfo=UTC),
        total=2780,
        discount_total=-120,
        stamps=300,
    )
    await _line(owner, newer, user_id, _new_id(), line_no=1)
    await _line(owner, newer, user_id, _new_id(), line_no=2)

    response = await api_client.get(
        "/api/receipts", params={"scope": "me", "from": "2026-11-01", "to": "2026-11-30"}
    )
    assert response.status_code == 200
    body = response.json()
    assert [receipt["id"] for receipt in body] == [newer, older]
    assert body[0] == {
        "id": newer,
        "user_id": str(user_id),
        "purchased_at": body[0]["purchased_at"],
        "store": "AH Centrum, Amsterdam",
        "total_cents": 2780,
        "discount_total_cents": -120,
        "stamps_cents": 300,
        "line_count": 2,
        "excluded": False,
        "tags": [],
    }
    assert body[0]["purchased_at"].startswith("2026-11-09T10:00:00")
    assert body[1]["line_count"] == 0


async def test_receipt_detail(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    user_id = await _user_id(api_client)
    receipt_id = await _receipt(
        owner, user_id, datetime(2026, 11, 9, 10, tzinfo=UTC), discount_total=-100
    )
    await _line(owner, receipt_id, user_id, _new_id(), line_no=1, share=-100)
    await owner.execute(
        "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
        " values ($1, $2, 'BONUS', '2e halve prijs', -100)",
        receipt_id,
        user_id,
    )

    response = await api_client.get(f"/api/receipts/{receipt_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == receipt_id
    assert body["line_count"] == 1
    assert [line["net_cents"] for line in body["lines"]] == [99]
    assert body["discounts"] == [{"type": "BONUS", "name": "2e halve prijs", "amount_cents": -100}]


async def test_receipt_detail_of_co_member(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    buyer = await make_api_client("Buyer")
    viewer_id, buyer_id = await _user_id(viewer), await _user_id(buyer)
    await _household(owner, buyer_id, viewer_id)
    receipt_id = await _receipt(owner, buyer_id, datetime(2026, 11, 9, 10, tzinfo=UTC))
    response = await viewer.get(f"/api/receipts/{receipt_id}")
    assert response.status_code == 200
    assert response.json()["user_id"] == str(buyer_id)


async def test_receipt_detail_of_stranger_404(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    alice = await make_api_client("Alice")
    stranger = await make_api_client("Stranger")
    receipt_id = await _receipt(owner, await _user_id(alice), datetime(2026, 11, 9, tzinfo=UTC))
    response = await stranger.get(f"/api/receipts/{receipt_id}")
    assert response.status_code == 404
    assert response.json()["detail"] == "not_found"
    assert (await stranger.get("/api/receipts/999999999999")).status_code == 404


async def test_product_purchases_price_per_kg(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client("Buyer")
    stranger = await make_api_client("Stranger")
    user_id, stranger_id = await _user_id(client), await _user_id(stranger)
    path = [(_new_id(), "Groente, aardappelen"), (_new_id(), "Paprika")]
    hq_id, webshop_id = await _product(owner, path, title="AH Paprika rood")
    first = await _receipt(owner, user_id, datetime(2026, 10, 1, 10, tzinfo=UTC))
    second = await _receipt(owner, user_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(
        owner, second, user_id, hq_id, quantity=2.0, unit_price=99, amount=198, flag="BB", share=-40
    )
    await _line(owner, first, user_id, hq_id, weight=0.758, unit="KG", unit_price=298, amount=226)
    others = await _receipt(owner, stranger_id, datetime(2026, 10, 5, tzinfo=UTC))
    await _line(owner, others, stranger_id, hq_id, amount=999)

    response = await client.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    assert response.status_code == 200
    body = response.json()
    assert body["product"] == {
        "webshop_id": webshop_id,
        "hq_id": hq_id,
        "title": "AH Paprika rood",
        "brand": "AH",
        "sales_unit_size": "1 l",
        "image_url": "https://img.example/p.jpg",
        "category_path": _nodes(path),
        "category_estimated": False,
        "estimated_from": None,
    }
    # A product stored without an AH response has no facts or prices to show.
    assert (body["facts"], body["today"], body["personal_offer"]) == (None, None, None)
    weighed, bonus = body["purchases"]
    assert weighed["receipt_id"] == first
    assert weighed["user_id"] == str(user_id)
    assert weighed["weight_amount"] == 0.758
    assert weighed["weight_unit"] == "KG"
    # AH's price of a weighed line is its price per kg.
    assert weighed["shelf_price_cents"] == 298
    assert (weighed["price_per_unit_cents"], weighed["price_unit"]) == (298, "kg")
    assert weighed["bonus"] is False
    assert bonus["receipt_id"] == second
    assert bonus["quantity"] == 2.0
    assert bonus["unit_price_cents"] == 99
    assert bonus["shelf_price_cents"] == 99
    assert bonus["price_per_size_cents"] == 99
    assert bonus["sales_unit_size"] == "1 l"
    assert (bonus["price_per_unit_cents"], bonus["price_unit"]) == (99, "l")
    assert bonus["amount_cents"] == 198
    assert bonus["net_cents"] == 158
    assert bonus["bonus"] is True
    assert "price_per_kg_cents" not in bonus


async def test_single_item_shelf_price_is_its_amount(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    """AH sends no unit price for one packaged item; the amount is its shelf price."""
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Zuur")], title="Kes augurken")
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id, amount=235, share=-35)
    body = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    [purchase] = body["purchases"]
    assert purchase["unit_price_cents"] is None
    assert purchase["shelf_price_cents"] == 235
    assert purchase["net_cents"] == 200
    # A receipt-wide discount spread over the line is no bonus.
    assert purchase["bonus"] is False


async def test_weighed_line_priced_per_sales_unit(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    """A loose product's receipt price is per kg; its sales unit can be another weight."""
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Groente")], title="Broccoli")
    await owner.execute(
        "update product_size set sales_unit_size = 'los per 500 g' where webshop_id = $1",
        webshop_id,
    )
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(
        owner, receipt_id, user_id, hq_id, weight=0.799, unit="KG", unit_price=378, amount=302
    )
    [purchase] = (
        await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    ).json()["purchases"]
    assert purchase["sales_unit_size"] == "los per 500 g"
    assert purchase["shelf_price_cents"] == 378
    assert purchase["price_per_size_cents"] == 189
    assert (purchase["price_per_unit_cents"], purchase["price_unit"]) == (378, "kg")
    assert (purchase["weight_amount"], purchase["net_cents"]) == (0.799, 302)


async def test_weighed_price_per_kg_from_grams(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Kaas")], title="Kaas")
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id, weight=250.0, unit="GRAM", amount=400)
    body = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    [purchase] = body["purchases"]
    assert (purchase["shelf_price_cents"], purchase["price_per_unit_cents"]) == (1600, 1600)
    assert purchase["price_unit"] == "kg"


async def test_purchases_keep_the_size_of_their_time(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Kaas")], title="Jonge kaas")
    await owner.execute(
        "update product_size set sales_unit_size = '500 g' where webshop_id = $1", webshop_id
    )
    await _resize(owner, webshop_id, "450 g", datetime(2026, 10, 15, tzinfo=UTC))
    for day in (1, 31):
        receipt_id = await _receipt(owner, user_id, datetime(2026, 10, day, 10, tzinfo=UTC))
        await _line(owner, receipt_id, user_id, hq_id, amount=499)
    body = (await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    assert body["product"]["sales_unit_size"] == "450 g"
    assert [
        (p["sales_unit_size"], p["shelf_price_cents"], p["price_per_unit_cents"], p["price_unit"])
        for p in body["purchases"]
    ] == [("500 g", 499, 998, "kg"), ("450 g", 499, 1109, "kg")]


async def test_piece_sizes_have_no_price_per_unit(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Fruit")], title="Avocado")
    await owner.execute(
        "update product_size set sales_unit_size = 'per stuk' where webshop_id = $1", webshop_id
    )
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id, amount=129)
    [purchase] = (
        await api_client.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    ).json()["purchases"]
    assert purchase["sales_unit_size"] == "per stuk"
    assert (purchase["price_per_unit_cents"], purchase["price_unit"]) == (None, None)


async def _catalogue_only(owner: asyncpg.Connection, path: Path, hq_id: int | None = None) -> int:
    """Insert a catalogue product that is not in the product table. Return its webshop id."""
    parent: int | None = None
    for node_id, node_name in path:
        await owner.execute(
            "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)",
            node_id,
            node_name,
            parent,
        )
        parent = node_id
    webshop_id = _new_id()
    await owner.execute(
        "insert into catalogue_product (webshop_id, hq_id, title, brand, sales_unit_size,"
        " shelf_cents, unit_price_cents, unit_price_unit, nutri_score, taxonomy_id, image_url,"
        " availability_label, last_seen_at)"
        " values ($1, $2, 'Melkan halfvol', 'Melkan', '1 l', 119, 119, 'l', 'B', $3,"
        " 'https://img.example/c.jpg', 'Alleen in de winkel', '2026-11-20T08:00:00Z')",
        webshop_id,
        hq_id,
        parent,
    )
    return webshop_id


async def test_catalogue_product_never_bought_has_info_and_no_purchases(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client("Browser")
    path = [(_new_id(), "Zuivel"), (_new_id(), "Melk")]
    webshop_id = await _catalogue_only(owner, path)

    response = await client.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    assert response.status_code == 200
    body = response.json()
    assert body["purchases"] == []
    assert body["product"]["title"] == "Melkan halfvol"
    assert body["product"]["brand"] == "Melkan"
    assert body["product"]["sales_unit_size"] == "1 l"
    assert body["product"]["image_url"] == "https://img.example/c.jpg"
    assert body["product"]["hq_id"] is None
    assert [node["name"] for node in body["product"]["category_path"]] == ["Zuivel", "Melk"]
    assert body["facts"]["nutri_score"] == "B"
    assert body["facts"]["availability"] == "store_only"
    assert body["today"] == {
        "fetched_at": "2026-11-20T08:00:00Z",
        "was_cents": 119,
        "now_cents": None,
        "unit_price_cents": 119,
        "unit_price_unit": "l",
        "offer": None,
    }
    assert body["personal_offer"] is None


async def test_product_in_the_product_table_never_bought_has_no_purchases(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client("Browser")
    _, webshop_id = await _product(owner, [(_new_id(), "Brood")], title="AH Volkoren")
    await owner.execute("update hq_product set webshop_id = null where webshop_id = $1", webshop_id)
    await owner.execute("update product set hq_id = null where webshop_id = $1", webshop_id)

    response = await client.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    assert response.status_code == 200
    assert response.json()["purchases"] == []
    assert response.json()["product"]["hq_id"] is None


async def test_purchases_of_a_shared_product_stay_in_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    buyer = await make_api_client("Buyer")
    stranger = await make_api_client("Stranger")
    buyer_id = await _user_id(buyer)
    hq_id, webshop_id = await _product(owner, [(_new_id(), "Zuivel")])
    receipt = await _receipt(owner, buyer_id, datetime(2026, 11, 1, 10, tzinfo=UTC))
    await _line(owner, receipt, buyer_id, hq_id, amount=129)

    bought = (await buyer.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()
    never = await stranger.get(f"/api/products/{webshop_id}", params={"scope": "me"})
    assert len(bought["purchases"]) == 1
    assert never.status_code == 200
    assert never.json()["purchases"] == []
    assert never.json()["product"]["title"] == bought["product"]["title"]


async def test_unknown_product_404(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(f"/api/products/{_new_id()}", params={"scope": "me"})
    assert response.status_code == 404
    assert response.json()["detail"] == "not_found"


async def test_unresolved_line_is_unknown(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 3, 10, tzinfo=UTC))
    hq_id = _new_id()
    await owner.execute("insert into hq_product (hq_id, webshop_id) values ($1, null)", hq_id)
    await _line(owner, receipt_id, user_id, hq_id, name="STATIEGELD")
    [line] = (
        await api_client.get(
            "/api/lines", params={"scope": "me", "from": "2026-11-03", "to": "2026-11-03"}
        )
    ).json()
    assert line["webshop_id"] is None
    assert line["title"] is None
    assert line["image_url"] is None
    assert line["category_path"] == []
    assert line["drill_path"] == []
    assert line["group"] == {
        "key": "unknown",
        "kind": "unknown",
        "name": "",
        "color": None,
        "rest": False,
    }


async def test_summary_first_purchase(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client("Buyer")
    user_id = await _user_id(client)
    await _receipt(owner, user_id, datetime(2026, 11, 21, 12, tzinfo=UTC))
    await _receipt(owner, user_id, datetime(2024, 8, 22, 12, tzinfo=UTC))
    response = await client.get("/api/summary", params={"scope": "me"})
    assert response.status_code == 200
    body = response.json()
    assert body["first_purchase_at"].startswith("2024-08-22")
    assert body["receipt_count"] == 2

    await owner.execute(
        "update receipt set excluded = true where user_id = $1 and purchased_at < $2",
        user_id,
        datetime(2025, 1, 1, tzinfo=UTC),
    )
    body = (await client.get("/api/summary", params={"scope": "me"})).json()
    assert body["first_purchase_at"].startswith("2026-11-21")
    assert body["receipt_count"] == 1

    empty = await make_api_client("Empty")
    response = await empty.get("/api/summary", params={"scope": "me"})
    assert response.json() == {"first_purchase_at": None, "receipt_count": 0}


@pytest.mark.parametrize(
    "params",
    [
        {"scope": "me", "from": "2026-11-30", "to": "2026-11-01"},
        {"scope": "me", "from": "2026-13-01", "to": "2026-12-31"},
        {"scope": "me", "from": "2026-02-30", "to": "2026-03-01"},
        {"scope": "me", "from": "21-11-2026", "to": "2026-12-31"},
        {"scope": "me", "from": "1700000000", "to": "2026-12-31"},
        {"scope": "me", "from": "2026-11-01", "to": "9999-12-31"},
        {"scope": "me", "from": "0001-01-01", "to": "2026-12-31"},
        {"scope": "me", "to": "2026-12-31"},
    ],
)
async def test_bad_range_is_invalid_request(
    api_client: httpx.AsyncClient, params: dict[str, str]
) -> None:
    for path in ("/api/lines", "/api/receipts"):
        response = await api_client.get(path, params=params)
        assert response.status_code == 422, (path, params)
        assert response.json()["detail"] == "invalid_request"


async def test_unknown_household_scope_404(api_client: httpx.AsyncClient) -> None:
    params = {"scope": f"household:{uuid4()}", "from": "2026-11-01", "to": "2026-11-30"}
    response = await api_client.get("/api/lines", params=params)
    assert response.status_code == 404
    assert response.json()["detail"] == "not_found"


TOO_BIG = 2**63
GROUP = "00000000-0000-0000-0000-000000000001"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", f"/api/receipts/{TOO_BIG}", None),
        ("GET", "/api/receipts/0", None),
        ("GET", f"/api/products/{TOO_BIG}?scope=me", None),
        ("GET", "/api/products/0?scope=me", None),
        ("PUT", f"/api/groups/{GROUP}/members/{TOO_BIG}", None),
        ("PUT", f"/api/groups/{GROUP}/members/0", None),
        ("DELETE", f"/api/groups/{GROUP}/members/{TOO_BIG}", None),
        ("PUT", f"/api/overrides/{TOO_BIG}", {"taxonomy_id": 1}),
        ("PUT", f"/api/overrides/{-TOO_BIG - 1}", {"taxonomy_id": 1}),
        ("PUT", "/api/overrides/1", {"taxonomy_id": TOO_BIG}),
        ("PUT", "/api/overrides/1", {"taxonomy_id": 0}),
        ("DELETE", f"/api/overrides/{TOO_BIG}", None),
    ],
)
async def test_ids_outside_bigint_are_invalid_request(
    api_client: httpx.AsyncClient, method: str, path: str, body: dict[str, int] | None
) -> None:
    response = await api_client.request(method, path, json=body)
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "invalid_request"
