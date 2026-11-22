"""Cheaper and healthier alternatives from the catalogue, and the basket at today's prices."""

import secrets
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest
from conftest import ClientFactory

from bonnetje.api.routes import alternatives as alternatives_routes

AMS = ZoneInfo("Europe/Amsterdam")


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


def _id() -> int:
    return 10**12 + secrets.randbelow(10**12)


def _today() -> date:
    return datetime.now(AMS).date()


def _at(days_ago: int) -> datetime:
    return datetime.combine(_today() - timedelta(days=days_ago), time(12), tzinfo=AMS)


async def _user_id(client: httpx.AsyncClient) -> UUID:
    return UUID((await client.get("/api/me")).json()["id"])


async def _leaf(owner: asyncpg.Connection, name: str = "Melk") -> int:
    top, leaf = _id(), _id()
    await owner.execute("insert into taxonomy (id, name) values ($1, 'Zuivel')", top)
    await owner.execute(
        "insert into taxonomy (id, name, parent_id) values ($1, $2, $3)", leaf, name, top
    )
    return leaf


async def _mine(
    owner: asyncpg.Connection,
    leaf: int,
    title: str,
    *,
    size: str = "1 l",
    was: int | None = 199,
    unit_price: int | None = 199,
    unit: str | None = "LT",
    nutri: str | None = None,
    fetched_days_ago: int = 1,
) -> tuple[int, int]:
    """Insert a product as a sync stores it. Return (hq_id, webshop_id)."""
    hq_id, webshop_id = _id(), _id()
    await owner.execute(
        "insert into product (webshop_id, hq_id, title, brand, sales_unit_size, image_url,"
        " fetched_at, was_cents, now_cents, unit_price_cents, unit_price_unit, nutri_score)"
        " values ($1, $2, $3, 'AH', $4, 'https://img/p', $5, $6, $6, $7, $8, $9)",
        webshop_id,
        hq_id,
        title,
        size,
        datetime.now(AMS) - timedelta(days=fetched_days_ago),
        was,
        unit_price,
        unit,
        nutri,
    )
    await owner.execute(
        "insert into product_taxonomy (webshop_id, taxonomy_id) values ($1, $2)", webshop_id, leaf
    )
    await owner.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
        " values ($1, $2, '-infinity')",
        webshop_id,
        size,
    )
    await owner.execute(
        "insert into hq_product (hq_id, webshop_id, resolved_at) values ($1, $2, now())",
        hq_id,
        webshop_id,
    )
    return hq_id, webshop_id


async def _cat(
    owner: asyncpg.Connection,
    leaf: int | None,
    title: str,
    *,
    size: str = "1 l",
    shelf: int | None = 199,
    unit_price: int | None = 199,
    unit: str | None = "l",
    nutri: str | None = None,
    webshop_id: int | None = None,
    hq_id: int | None = None,
    store: bool = True,
    gone: bool = False,
    brand: str = "Merk",
) -> tuple[int | None, int]:
    """Insert a catalogue product. Return (hq_id, webshop_id)."""
    webshop_id = webshop_id or _id()
    hq_id = (hq_id or _id()) if store else None
    await owner.execute(
        "insert into catalogue_product (webshop_id, hq_id, title, brand, sales_unit_size,"
        " shelf_cents, unit_price_cents, unit_price_unit, nutri_score, taxonomy_id, image_url,"
        " last_seen_at, gone_at)"
        " values ($1, $2, $3, $11, $4, $5, $6, $7, $8, $9, 'https://img/c', now(),"
        " case when $10 then now() end)",
        webshop_id,
        hq_id,
        title,
        size,
        shelf,
        unit_price,
        unit,
        nutri,
        leaf,
        gone,
        brand,
    )
    return hq_id, webshop_id


async def _buy(
    owner: asyncpg.Connection,
    user_id: UUID,
    hq_id: int,
    days_ago: int,
    *,
    quantity: float = 1,
    amount: int = 199,
    weight: float | None = None,
    name: str = "AH PRODUCT",
) -> None:
    receipt_id = await owner.fetchval(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents)"
        " values ($1, $2, $3, $4) returning id",
        user_id,
        f"r-{secrets.token_hex(8)}",
        _at(days_ago),
        amount,
    )
    await owner.execute(
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
        " weight_amount, weight_unit, amount_cents) values ($1, $2, 1, $3, $4, $5, $6, $7, $8)",
        receipt_id,
        user_id,
        hq_id,
        name,
        quantity,
        weight,
        "KG" if weight is not None else None,
        amount,
    )


async def _household(owner: asyncpg.Connection, *user_ids: UUID) -> UUID:
    household_id = await owner.fetchval(
        "insert into household (name, created_by) values ('Thuis', $1) returning id", user_ids[0]
    )
    for index, user_id in enumerate(user_ids):
        await owner.execute(
            "insert into household_member (household_id, user_id, role) values ($1, $2, $3)",
            household_id,
            user_id,
            "owner" if index == 0 else "member",
        )
    assert household_id is not None
    return household_id


async def _get(client: httpx.AsyncClient, path: str, **params: Any) -> Any:
    response = await client.get(path, params={"scope": "me", **params})
    assert response.status_code == 200, response.text
    return response.json()


async def _buy_yearly(owner: asyncpg.Connection, user: UUID, hq_id: int, **kwargs: Any) -> None:
    """Buy a product on three days, the first a year ago, so amounts need no scaling."""
    for days_ago in (364, 180, 10):
        await _buy(owner, user, hq_id, days_ago, **kwargs)


# ---- Cheaper ----


async def test_cheaper_ranks_alternatives_by_yearly_saving_on_the_same_basis(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    milk_hq, milk_id = await _mine(owner, leaf, "AH Halfvolle melk")
    await _buy_yearly(owner, user, milk_hq, quantity=2, amount=398)
    _, cheap_id = await _cat(owner, leaf, "Cheap halfvolle melk", shelf=150, unit_price=150)
    known_hq, known_id = await _cat(
        owner, leaf, "Known halfvolle melk", size="2 l", shelf=340, unit_price=170
    )
    await _buy(owner, user, known_hq or 0, 30, amount=340)
    await _cat(owner, leaf, "Barely", unit_price=190)
    await _cat(owner, leaf, "Per kg", unit_price=100, unit="kg")
    await _cat(owner, leaf, "Per item", unit_price=None, unit=None, shelf=50)
    await _cat(owner, await _leaf(owner, "Kaas"), "Elsewhere", unit_price=100)
    await _cat(owner, leaf, "Gone", unit_price=100, gone=True)
    await _cat(owner, leaf, "Online only", unit_price=100, store=False)
    # The crawl also finds the product itself; it is never its own alternative.
    await _cat(owner, leaf, "AH Halfvolle melk", webshop_id=milk_id, hq_id=milk_hq)

    body = await _get(api_client, "/api/alternatives/cheaper")

    assert body["total"] == 1
    [item] = body["items"]
    assert item["product"]["webshop_id"] == milk_id
    assert item["product"]["title"] == "AH Halfvolle melk"
    assert (item["basis"], item["price_cents"]) == ("l", 199)
    assert item["yearly_amount"] == pytest.approx(6.0)
    assert item["yearly_spend_cents"] == 3 * 398
    assert [(a["product"]["webshop_id"], a["known"]) for a in item["alternatives"]] == [
        (cheap_id, False),
        (known_id, True),
    ]
    cheap, known = item["alternatives"]
    assert (cheap["price_cents"], cheap["yearly_saving_cents"]) == (150, 6 * 49)
    assert (known["price_cents"], known["yearly_saving_cents"]) == (170, 6 * 29)
    assert known["product"]["sales_unit_size"] == "2 l"
    assert known["product"]["shelf_cents"] == 340


async def test_cheaper_compares_per_item_only_when_neither_has_a_unit_price(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner, "Komkommer")
    hq_id, _ = await _mine(
        owner, leaf, "AH Komkommer", size="per stuk", was=85, unit_price=None, unit=None
    )
    await _buy_yearly(owner, user, hq_id, amount=85)
    _, item_id = await _cat(
        owner, leaf, "Cheap item", size="per stuk", shelf=60, unit_price=None, unit=None
    )
    await _cat(owner, leaf, "Has unit price", shelf=30, unit_price=60, unit="kg")

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]

    assert (item["basis"], item["price_cents"], item["yearly_amount"]) == ("item", 85, 3)
    [alternative] = item["alternatives"]
    assert alternative["product"]["webshop_id"] == item_id
    assert alternative["yearly_saving_cents"] == 3 * 25


async def test_cheaper_items_are_ordered_by_best_saving_and_paged(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    small_hq, small_id = await _mine(owner, leaf, "Small saving")
    big_hq, big_id = await _mine(owner, leaf, "Big saving", unit_price=400, was=400)
    rare_hq, _ = await _mine(owner, leaf, "Bought twice")
    await _buy_yearly(owner, user, small_hq)
    await _buy_yearly(owner, user, big_hq, amount=400)
    await _buy(owner, user, rare_hq, 20)
    await _buy(owner, user, rare_hq, 10)
    await _cat(owner, leaf, "Alternative", shelf=150, unit_price=150)

    body = await _get(api_client, "/api/alternatives/cheaper")
    assert [item["product"]["webshop_id"] for item in body["items"]] == [big_id, small_id]

    page = await _get(api_client, "/api/alternatives/cheaper", limit=1, offset=1)
    assert page["total"] == 2
    assert [item["product"]["webshop_id"] for item in page["items"]] == [small_id]


async def test_cheaper_scales_a_short_history_to_a_year(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    hq_id, _ = await _mine(owner, leaf, "Melk")
    for days_ago in (90, 60, 30):
        await _buy(owner, user, hq_id, days_ago)
    await _cat(owner, leaf, "Cheap", shelf=150, unit_price=150)

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]

    assert item["yearly_amount"] == pytest.approx(3 * 365 / 91)


async def test_weighed_purchases_count_their_weight(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner, "Broccoli")
    hq_id, _ = await _mine(
        owner, leaf, "AH Broccoli", size="los per 500 g", was=129, unit_price=258, unit="KG"
    )
    await _buy_yearly(owner, user, hq_id, weight=0.5, amount=129)
    await _cat(owner, leaf, "Cheap broccoli", size="500 g", shelf=99, unit_price=198, unit="kg")

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]

    assert (item["basis"], item["yearly_amount"]) == ("kg", pytest.approx(1.5))
    assert item["alternatives"][0]["yearly_saving_cents"] == round(1.5 * 60)


# ---- Healthier ----


async def test_healthier_needs_a_better_grade_at_a_similar_price(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner, "Frisdrank")
    cola_hq, cola_id = await _mine(owner, leaf, "Cola", nutri="D")
    await _buy_yearly(owner, user, cola_hq)
    _, b_id = await _cat(owner, leaf, "Grade B", nutri="B", unit_price=210)
    c_hq, c_id = await _cat(owner, leaf, "Grade C", nutri="C", unit_price=180)
    _, a_id = await _cat(owner, leaf, "Grade A dear", nutri="A", unit_price=260)
    await _cat(owner, leaf, "Same grade", nutri="D", unit_price=100)
    await _cat(owner, leaf, "Per kg", nutri="A", unit_price=100, unit="kg")
    await _cat(owner, leaf, "No grade", unit_price=100)
    await _buy(owner, user, c_hq or 0, 30)

    body = await _get(api_client, "/api/alternatives/healthier")

    assert (body["total"], body["tolerance"]) == (1, 0.1)
    [item] = body["items"]
    assert item["product"]["webshop_id"] == cola_id
    assert (item["product"]["nutri_score"], item["basis"], item["price_cents"]) == ("D", "l", 199)
    found = [
        (a["product"]["webshop_id"], a["grades_better"], a["known"]) for a in item["alternatives"]
    ]
    assert found == [(b_id, 2, False), (c_id, 1, True)]
    assert item["alternatives"][0]["price_change"] == pytest.approx(210 / 199 - 1)

    wider = await _get(api_client, "/api/alternatives/healthier", tolerance=0.5)
    assert [a["product"]["webshop_id"] for a in wider["items"][0]["alternatives"]][0] == a_id


async def test_healthier_skips_products_without_a_grade(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    hq_id, _ = await _mine(owner, leaf, "Ungraded")
    await _buy_yearly(owner, user, hq_id)
    await _cat(owner, leaf, "Graded", nutri="A", unit_price=150)

    assert (await _get(api_client, "/api/alternatives/healthier"))["items"] == []


# ---- Scopes ----


async def test_alternatives_follow_the_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    alice_client = await make_api_client("Alice")
    bob_client = await make_api_client("Bob")
    eve_client = await make_api_client("Eve")
    alice, bob = await _user_id(alice_client), await _user_id(bob_client)
    leaf = await _leaf(owner)
    hq_id, milk_id = await _mine(owner, leaf, "Melk")
    await _buy_yearly(owner, alice, hq_id)
    alt_hq, _ = await _cat(owner, leaf, "Cheap", shelf=150, unit_price=150)
    await _buy(owner, bob, alt_hq or 0, 30)
    household = await _household(owner, alice, bob)

    assert (await _get(bob_client, "/api/alternatives/cheaper"))["items"] == []
    [mine] = (await _get(alice_client, "/api/alternatives/cheaper"))["items"]
    assert mine["alternatives"][0]["known"] is False
    shared = await _get(bob_client, "/api/alternatives/cheaper", scope=f"household:{household}")
    [item] = shared["items"]
    assert item["product"]["webshop_id"] == milk_id
    assert item["alternatives"][0]["known"] is True
    for path in ("/api/alternatives/cheaper", "/api/alternatives/healthier"):
        response = await eve_client.get(path, params={"scope": f"household:{household}"})
        assert response.status_code == 404
    response = await eve_client.get(
        "/api/basket-now",
        params={"scope": f"household:{household}", "period": "month", "date": "2026-01-01"},
    )
    assert response.status_code == 404


# ---- Precise matches, the rest of the category, and hidden suggestions ----


async def _milk_shelf(owner: asyncpg.Connection, user: UUID) -> dict[str, int]:
    """A regular halfvolle melk with two precise matches and three other cheaper products."""
    leaf = await _leaf(owner)
    milk_hq, milk_id = await _mine(owner, leaf, "AH Halfvolle melk")
    await _buy_yearly(owner, user, milk_hq)
    ids = {"milk": milk_id}
    for key, title, cents in [
        ("boer", "Boer halfvolle melk", 120),
        ("merk", "Merk halfvolle melk", 150),
        ("choco", "Chocolademelk", 100),
        ("drank", "Yoghurtdrank", 110),
        ("vla", "Vanillevla", 160),
    ]:
        _, ids[key] = await _cat(owner, leaf, title, shelf=cents, unit_price=cents)
    return ids


def _ids(alternatives: list[dict[str, Any]]) -> list[int]:
    return [alt["product"]["webshop_id"] for alt in alternatives]


async def test_precise_matches_come_first_and_the_other_products_are_kept(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    ids = await _milk_shelf(owner, await _user_id(api_client))

    body = await _get(api_client, "/api/alternatives/cheaper")

    [item] = body["items"]
    assert _ids(item["alternatives"]) == [ids["boer"], ids["merk"]]
    assert _ids(item["others"]) == [ids["choco"], ids["drank"], ids["vla"]]
    assert item["others_total"] == 3
    assert item["category"] == "Melk"
    # The headline counts the best precise match only, not the cheaper chocolate milk.
    assert body["yearly_saving_cents"] == item["alternatives"][0]["yearly_saving_cents"]


async def test_a_hidden_suggestion_disappears_until_it_is_shown_again(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    ids = await _milk_shelf(owner, await _user_id(api_client))
    pair = f"/api/alternatives/hidden/{ids['milk']}/{ids['boer']}"

    assert (await api_client.put(pair)).status_code == 204
    assert (await api_client.put(pair)).status_code == 204

    body = await _get(api_client, "/api/alternatives/cheaper")
    [item] = body["items"]
    assert _ids(item["alternatives"]) == [ids["merk"]]
    assert ids["boer"] not in _ids(item["others"])
    assert body["yearly_saving_cents"] == item["alternatives"][0]["yearly_saving_cents"]
    [hidden] = (await api_client.get("/api/alternatives/hidden")).json()
    assert hidden["webshop_id"] == ids["milk"]
    assert hidden["title"] == "AH Halfvolle melk"
    assert hidden["alternative_webshop_id"] == ids["boer"]
    assert hidden["alternative_title"] == "Boer halfvolle melk"

    assert (await api_client.delete(pair)).status_code == 204
    assert (await api_client.delete(pair)).status_code == 204

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]
    assert _ids(item["alternatives"]) == [ids["boer"], ids["merk"]]
    assert (await api_client.get("/api/alternatives/hidden")).json() == []


async def test_a_product_cannot_be_hidden_as_its_own_alternative(
    api_client: httpx.AsyncClient,
) -> None:
    response = await api_client.put("/api/alternatives/hidden/5/5")
    assert response.status_code == 422


async def test_a_user_can_hide_only_so_many_suggestions(
    api_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(alternatives_routes, "MAX_HIDDEN", 2)
    assert (await api_client.put("/api/alternatives/hidden/1/2")).status_code == 204
    assert (await api_client.put("/api/alternatives/hidden/1/3")).status_code == 204

    refused = await api_client.put("/api/alternatives/hidden/1/4")

    assert refused.status_code == 422
    # A pair already hidden still goes through, and showing one makes room.
    assert (await api_client.put("/api/alternatives/hidden/1/3")).status_code == 204
    assert (await api_client.delete("/api/alternatives/hidden/1/2")).status_code == 204
    assert (await api_client.put("/api/alternatives/hidden/1/4")).status_code == 204


async def test_hidden_suggestions_are_per_user_also_in_a_household(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    alice_client = await make_api_client("Alice")
    bob_client = await make_api_client("Bob")
    alice, bob = await _user_id(alice_client), await _user_id(bob_client)
    ids = await _milk_shelf(owner, alice)
    household = await _household(owner, alice, bob)
    scope = f"household:{household}"
    pair = f"/api/alternatives/hidden/{ids['milk']}/{ids['boer']}"

    assert (await bob_client.put(pair)).status_code == 204

    [bob_item] = (await _get(bob_client, "/api/alternatives/cheaper", scope=scope))["items"]
    [alice_item] = (await _get(alice_client, "/api/alternatives/cheaper", scope=scope))["items"]
    assert _ids(bob_item["alternatives"]) == [ids["merk"]]
    assert _ids(alice_item["alternatives"]) == [ids["boer"], ids["merk"]]
    assert (await alice_client.get("/api/alternatives/hidden")).json() == []
    # Alice cannot show Bob's hidden suggestion again.
    assert (await alice_client.delete(pair)).status_code == 204
    assert len((await bob_client.get("/api/alternatives/hidden")).json()) == 1
    rows = await owner.fetch(
        "select user_id from hidden_alternative where webshop_id = $1", ids["milk"]
    )
    assert [row["user_id"] for row in rows] == [bob]


async def test_a_brand_line_product_uses_ahs_similar_products_once_they_are_cached(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner, "Mayonaise")
    mayo_hq, mayo_id = await _mine(owner, leaf, "AH Zaanse mayonaise", size="325 ml")
    await _buy_yearly(owner, user, mayo_hq)
    _, bigger = await _cat(
        owner, leaf, "AH Zaanse mayonaise", size="650 ml", unit_price=150, brand="AH"
    )
    # A second product with the line word, dearer than mine: a word one product alone uses
    # is no brand-line word.
    await _cat(owner, leaf, "AH Zaanse halfvolle mayonaise", unit_price=900, brand="AH")
    _, calve = await _cat(owner, leaf, "Calvé Mayonaise", unit_price=150, brand="Calvé")
    _, remia = await _cat(owner, leaf, "Remia Mayonaise", unit_price=140, brand="Remia")
    _, merk = await _cat(owner, leaf, "Merk Mayonaise", unit_price=130)
    _, gouda = await _cat(owner, leaf, "Gouda's Mayonaise", unit_price=120, brand="Gouda's")

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]
    assert item["alternatives"] == []
    assert item["similar_pending"] is True
    assert set(_ids(item["others"])) == {bigger, calve, remia, merk, gouda}
    wanted = await owner.fetchrow("select * from ah_similar where webshop_id = $1", mayo_id)
    assert wanted is not None and wanted["fetched_at"] is None

    await owner.execute(
        "update ah_similar set similar_ids = $2, fetched_at = now() where webshop_id = $1",
        mayo_id,
        [bigger, calve, 1, remia, merk],
    )

    [item] = (await _get(api_client, "/api/alternatives/cheaper"))["items"]
    # The same product in another size is left out of AH's list; the first three remain.
    assert _ids(item["alternatives"]) == [merk, remia, calve]
    assert item["similar_pending"] is False
    assert set(_ids(item["others"])) == {bigger, gouda}


# ---- Basket at today's prices ----


async def test_basket_now_prices_a_past_period_at_the_latest_shelf_prices(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    first = (_today().replace(day=1) - timedelta(days=40)).replace(day=1)
    days_ago = (_today() - first).days - 2
    milk_hq, milk_id = await _mine(owner, leaf, "Melk", fetched_days_ago=10)
    await _cat(owner, leaf, "Melk", webshop_id=milk_id, hq_id=milk_hq, shelf=219, unit_price=219)
    broccoli_hq, broccoli_id = await _mine(
        owner, leaf, "Broccoli", size="los per 500 g", was=160, unit_price=320, unit="KG"
    )
    unknown_hq = _id()
    unpriced_hq, unpriced_id = await _mine(owner, leaf, "Unpriced", was=None, unit_price=None)
    await _buy(owner, user, milk_hq, days_ago, quantity=2, amount=398, name="AH MELK")
    await _buy(owner, user, broccoli_hq, days_ago, weight=0.5, amount=149)
    await _buy(owner, user, unknown_hq, days_ago, amount=100, name="ONBEKEND")
    await _buy(owner, user, unpriced_hq, days_ago, amount=50)
    await _buy(owner, user, milk_hq, 0, amount=199)

    body = await _get(api_client, "/api/basket-now", period="month", date=first.isoformat())

    assert body["period_from"] == first.isoformat()
    lines = {line["webshop_id"]: line for line in body["lines"]}
    assert set(lines) == {milk_id, broccoli_id}
    milk = lines[milk_id]
    assert (milk["quantity"], milk["paid_cents"], milk["now_cents"]) == (2, 398, 438)
    assert (milk["difference_cents"], milk["priced_by"]) == (40, "item")
    broccoli = lines[broccoli_id]
    assert (broccoli["paid_cents"], broccoli["now_cents"], broccoli["priced_by"]) == (
        149,
        160,
        "kg",
    )
    assert broccoli["weight_kg"] == pytest.approx(0.5)
    assert (body["paid_cents"], body["now_cents"]) == (398 + 149, 438 + 160)
    assert body["difference_cents"] == 40 + 11
    assert body["change"] == pytest.approx((438 + 160) / (398 + 149) - 1)
    assert body["uncovered_paid_cents"] == 150
    assert body["coverage"] == pytest.approx((398 + 149) / (398 + 149 + 150))
    uncovered = {(line["hq_id"], line["reason"]) for line in body["uncovered"]}
    assert uncovered == {(unknown_hq, "unknown_product"), (unpriced_hq, "no_price")}
    assert {line["webshop_id"] for line in body["uncovered"]} == {None, unpriced_id}
    assert body["lines_total"] == 2


async def test_basket_now_prices_a_changed_pack_size_per_litre(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    hq_id, webshop_id = await _mine(owner, leaf, "Sap", size="900 ml", was=225, unit_price=250)
    changed = _at(5)
    await owner.execute(
        "update product_size set sales_unit_size = '1 l', valid_to = $2 where webshop_id = $1",
        webshop_id,
        changed,
    )
    await owner.execute(
        "insert into product_size (webshop_id, sales_unit_size, valid_from)"
        " values ($1, '900 ml', $2)",
        webshop_id,
        changed,
    )
    await _buy(owner, user, hq_id, 20, amount=210)

    body = await _get(api_client, "/api/basket-now", period="year", date=_at(20).date().isoformat())

    [line] = body["lines"]
    assert (line["paid_cents"], line["now_cents"], line["priced_by"]) == (210, 250, "l")


async def test_basket_now_pages_lines_by_what_was_paid(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    cheap_hq, _ = await _mine(owner, leaf, "Cheap", was=100)
    dear_hq, dear_id = await _mine(owner, leaf, "Dear", was=500)
    await _buy(owner, user, cheap_hq, 3, amount=100)
    await _buy(owner, user, dear_hq, 3, amount=500)
    day = _at(3).date().isoformat()

    body = await _get(api_client, "/api/basket-now", period="year", date=day, limit=1)

    assert body["lines_total"] == 2
    assert [line["webshop_id"] for line in body["lines"]] == [dear_id]
    assert body["paid_cents"] == 600


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/basket-now", {"period": "week", "date": "2026-01-01"}),
        ("/api/basket-now", {"period": "month", "date": "2026-02-30"}),
        ("/api/alternatives/cheaper", {"limit": 101}),
        ("/api/alternatives/cheaper", {"offset": -1}),
        ("/api/alternatives/healthier", {"tolerance": 1.5}),
    ],
)
async def test_bad_parameters_are_refused(
    api_client: httpx.AsyncClient, path: str, params: dict[str, Any]
) -> None:
    response = await api_client.get(path, params={"scope": "me", **params})
    assert response.status_code == 422


async def test_catalogue_status(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    await owner.execute("truncate catalogue_crawl")
    await owner.execute(
        "insert into catalogue_crawl (started_at, todo, requests, failed) values"
        ' (now(), \'[1, 2]\', 7, \'[{"category": 6409, "page": 12, "error": "boom"}]\')'
    )

    body = (await api_client.get("/api/catalogue")).json()

    assert body["enabled"] is True
    assert body["products"] >= 0
    assert body["crawl"]["requests"] == 7
    assert body["crawl"]["finished_at"] is None
    assert body["crawl"]["categories_left"] == 2
    assert body["crawl"]["failed"] == [{"category": 6409, "page": 12, "error": "boom"}]
