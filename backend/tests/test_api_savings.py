"""Bonus savings and offers on staples, through the API."""

import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_alternatives import _buy, _get, _household, _leaf, _mine, _today, _user_id

from bonnetje.db.engine import user_session
from bonnetje.insights.alternatives import regular_lines
from bonnetje.insights.offers import staple_products
from bonnetje.lines import load_lines
from bonnetje.periods import AMSTERDAM


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _receipt(
    owner: asyncpg.Connection,
    user_id: UUID,
    at: datetime,
    lines: list[tuple[int, str, int, str | None]],
    discounts: list[tuple[str, str, int]],
) -> None:
    """Store a receipt with (hq id, name, amount, flag) lines and (type, name, amount) discounts."""
    receipt_id = await owner.fetchval(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents,"
        " discount_total_cents) values ($1, $2, $3, $4, $5) returning id",
        user_id,
        f"r-{secrets.token_hex(8)}",
        at,
        sum(amount for _, _, amount, _ in lines) + sum(amount for _, _, amount in discounts),
        sum(amount for _, _, amount in discounts),
    )
    for line_no, (hq_id, name, amount, flag) in enumerate(lines, start=1):
        await owner.execute(
            "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
            " amount_cents, discount_flag) values ($1, $2, $3, $4, $5, 1, $6, $7)",
            receipt_id,
            user_id,
            line_no,
            hq_id,
            name,
            amount,
            flag,
        )
    for kind, name, amount in discounts:
        await owner.execute(
            "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
            " values ($1, $2, $3, $4, $5)",
            receipt_id,
            user_id,
            kind,
            name,
            amount,
        )


def _on(day: date) -> datetime:
    return datetime.combine(day, time(12), tzinfo=AMSTERDAM)


def _hq() -> int:
    return 10**12 + secrets.randbelow(10**12)


OCTOBER = {"from": "2026-10-01", "to": "2026-10-31"}


def _kinds(body: dict[str, Any]) -> dict[str, tuple[int, int]]:
    return {kind["kind"]: (kind["saved_cents"], kind["count"]) for kind in body["kinds"]}


# ---- Savings ----


async def test_savings_split_by_kind_with_counts_top_products_and_last_year(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    melk_hq, melk = await _mine(owner, leaf, "AH Halfvolle melk")
    kaas, kip = _hq(), _hq()
    await _receipt(
        owner,
        user,
        _on(date(2026, 10, 15)),
        [(melk_hq, "AH MELK", 300, "B"), (kaas, "KAAS", 200, "BB"), (kip, "KIP", 500, None)],
        [
            ("BONUS", "HAK", -100),
            ("BONUS", "BIO PREMIUM", -50),
            ("BBOX", "ExcJuanita25", -40),
            ("200", "MIJN AH MILES", -100),
            ("KRAS", "AA,SPORTWATE", -150),
            ("NEWTYPE", "NEVER SEEN", -5),
        ],
    )
    await _receipt(
        owner,
        user,
        _on(date(2026, 10, 20)),
        [(melk_hq, "AH MELK", 300, "B")],
        [("BONUS", "HAK", -30)],
    )
    # A year earlier, and just outside the period.
    await _receipt(
        owner, user, _on(date(2025, 10, 3)), [(kip, "KIP", 500, "B")], [("BONUS", "X", -70)]
    )
    await _receipt(
        owner, user, _on(date(2026, 11, 1)), [(kip, "KIP", 500, "B")], [("BONUS", "X", -999)]
    )

    body = await _get(api_client, "/api/savings", **OCTOBER)

    assert _kinds(body) == {
        "bonus": (130, 2),
        "bonus_box": (40, 1),
        "premium": (50, 1),
        "receipt": (100, 1),
        "other": (155, 2),
    }
    assert [kind["kind"] for kind in body["kinds"]] == [
        "bonus",
        "bonus_box",
        "premium",
        "receipt",
        "other",
    ]
    assert body["saved_cents"] == 475
    assert body["spent_cents"] == 1000 - 445 + 300 - 30
    assert [
        (p["webshop_id"], p["title"], p["saved_cents"], p["times"]) for p in body["products"]
    ] == [
        (melk, "AH Halfvolle melk", 180, 2),
        (None, "KAAS", 40, 1),
    ]
    assert body["products"][1]["hq_id"] == kaas
    previous = body["previous_year"]
    assert (previous["period_from"], previous["period_to"]) == ("2025-10-01", "2025-10-31")
    assert previous["saved_cents"] == 70
    assert _kinds(previous)["bonus"] == (70, 1)


async def test_savings_of_an_empty_period_are_zero(api_client: httpx.AsyncClient) -> None:
    body = await _get(api_client, "/api/savings", **OCTOBER)
    assert body["saved_cents"] == 0
    assert body["products"] == []
    assert all(kind["saved_cents"] == 0 and kind["count"] == 0 for kind in body["kinds"])


async def test_savings_keep_to_the_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    alice_client = await make_api_client("Alice")
    bob_client = await make_api_client("Bob")
    carol_client = await make_api_client("Carol")
    alice, bob, carol = [await _user_id(c) for c in (alice_client, bob_client, carol_client)]
    day = _on(date(2026, 10, 10))
    await _receipt(owner, alice, day, [(_hq(), "A", 400, "B")], [("BONUS", "A", -100)])
    await _receipt(owner, bob, day, [(_hq(), "B", 400, "BB")], [("BBOX", "B", -20)])
    await _receipt(owner, carol, day, [(_hq(), "C", 400, "B")], [("BONUS", "C", -7)])
    household = await _household(owner, alice, bob)

    mine = await _get(alice_client, "/api/savings", **OCTOBER)
    assert mine["saved_cents"] == 100
    shared = await _get(alice_client, "/api/savings", **OCTOBER, scope=f"household:{household}")
    assert _kinds(shared)["bonus"] == (100, 1)
    assert _kinds(shared)["bonus_box"] == (20, 1)
    assert shared["saved_cents"] == 120

    outsider = await carol_client.get(
        "/api/savings", params={"scope": f"household:{household}", **OCTOBER}
    )
    assert outsider.status_code == 404
    assert (await _get(carol_client, "/api/savings", **OCTOBER))["saved_cents"] == 7


async def test_savings_refuse_bad_days(api_client: httpx.AsyncClient) -> None:
    for params in (
        {"from": "2026-10-31", "to": "2026-10-01"},
        {"from": "2026-02-30", "to": "2026-03-01"},
        {"from": "0001-01-01", "to": "0001-01-31"},
        {"from": "0001-01-02", "to": "0001-01-31"},
        {"from": "0002-01-01", "to": "0002-01-31"},
    ):
        response = await api_client.get("/api/savings", params={"scope": "me", **params})
        assert response.status_code == 422, params


# ---- Offers on staples ----


def _offer(kind: str, description: str, **fields: Any) -> str:
    offer: dict[str, Any] = {
        "kind": kind,
        "title": fields.pop("title", "Alle melk"),
        "description": description,
        "theme": fields.pop("theme", "BONUS"),
        "segment_id": 1,
        "mechanism": "PERCENTAGE",
        "percentage": 25.0,
        "price_cents": None,
        "count": None,
        "free_count": None,
        "unit": None,
    }
    offer.update(fields)
    return json.dumps(offer)


async def _staple(
    owner: asyncpg.Connection,
    user: UUID,
    leaf: int,
    title: str,
    *,
    days: tuple[int, ...] = (60, 30, 5),
    offer: str | None = None,
    fetched_days_ago: float = 1,
) -> int:
    hq_id, webshop_id = await _mine(owner, leaf, title)
    for days_ago in days:
        await _buy(owner, user, hq_id, days_ago)
    await owner.execute(
        "update product set offer = $2::jsonb, fetched_at = $3, was_cents = 200,"
        " now_cents = case when $2::jsonb is null then 200 else 150 end where webshop_id = $1",
        webshop_id,
        offer,
        datetime.now(UTC) - timedelta(days=fetched_days_ago),
    )
    return webshop_id


async def _own_offer(
    owner: asyncpg.Connection, user: UUID, webshop_id: int, days_ago: float, offer: str
) -> None:
    await owner.execute(
        "insert into personal_price (user_id, webshop_id, observed_at, now_cents, offer, raw)"
        " values ($1, $2, $3, 180, $4::jsonb, '{}'::jsonb)",
        user,
        webshop_id,
        datetime.now(UTC) - timedelta(days=days_ago),
        offer,
    )


async def test_offers_on_staples_seen_this_week(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    melk = await _staple(owner, user, leaf, "Melk", offer=_offer("NATIONAL", "25% korting"))
    await _staple(
        owner, user, leaf, "Niet regelmatig", days=(30, 5), offer=_offer("NATIONAL", "1+1")
    )
    await _staple(
        owner,
        user,
        leaf,
        "Oud aanbod",
        offer=_offer("NATIONAL", "2e halve prijs"),
        fetched_days_ago=8,
    )
    await _staple(
        owner, user, leaf, "Alleen online", offer=_offer("AHONLINE", "35% volume voordeel")
    )
    await _staple(owner, user, leaf, "Geen aanbod")
    bio = await _staple(owner, user, leaf, "Bio yoghurt")
    await _own_offer(
        owner,
        user,
        bio,
        2,
        _offer("PERSONAL", "10% KORTING", title="Bio Premium", theme="PREMIUM", percentage=10.0),
    )
    gone = await _staple(owner, user, leaf, "Oud persoonlijk")
    await _own_offer(owner, user, gone, 8, _offer("PERSONAL", "20% korting", theme="PERSONAL"))

    body = await _get(api_client, "/api/offers")

    assert body["staples"] == 6
    assert body["total"] == 2
    first, second = body["items"]
    assert (first["webshop_id"], first["kind"], first["label"]) == (melk, "bonus", "25% korting")
    assert first["offer_title"] == "Alle melk"
    assert first["mechanism"] == "PERCENTAGE"
    assert (first["was_cents"], first["now_cents"], first["days_bought"]) == (200, 150, 3)
    assert first["share"] == 0.25
    assert (second["webshop_id"], second["kind"], second["label"]) == (
        bio,
        "premium",
        "10% KORTING",
    )
    assert second["now_cents"] == 180


async def test_an_own_offer_wins_over_the_one_for_everyone(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    melk = await _staple(owner, user, leaf, "Melk", offer=_offer("NATIONAL", "25% korting"))
    await _own_offer(owner, user, melk, 1, _offer("PERSONAL", "40% korting", theme="PERSONAL"))
    [item] = (await _get(api_client, "/api/offers"))["items"]
    assert (item["kind"], item["label"]) == ("personal", "40% korting")


async def test_offers_keep_to_the_scope_and_the_viewers_own_offers(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    alice_client = await make_api_client("Alice")
    bob_client = await make_api_client("Bob")
    alice, bob = await _user_id(alice_client), await _user_id(bob_client)
    leaf = await _leaf(owner)
    kaas = await _staple(owner, bob, leaf, "Kaas", offer=_offer("NATIONAL", "1+1 gratis"))
    brood = await _staple(owner, bob, leaf, "Brood")
    await _own_offer(owner, bob, brood, 1, _offer("PERSONAL", "Bobs korting", theme="PERSONAL"))

    assert (await _get(alice_client, "/api/offers"))["items"] == []
    household = await _household(owner, alice, bob)
    shared = await _get(alice_client, "/api/offers", scope=f"household:{household}")
    # Bob's staples count for the household, but Bob's own offer is only Bob's.
    assert [item["webshop_id"] for item in shared["items"]] == [kaas]
    bobs = await _get(bob_client, "/api/offers")
    assert {item["webshop_id"] for item in bobs["items"]} == {kaas, brood}


async def test_offers_page(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    for n in range(3):
        await _staple(owner, user, leaf, f"Product {n}", offer=_offer("NATIONAL", f"{n}"))
    body = await _get(api_client, "/api/offers", limit=2, offset=1)
    assert body["total"] == 3
    assert len(body["items"]) == 2


async def test_staples_are_the_regular_products_of_the_alternatives(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    hq_a, a = await _mine(owner, leaf, "Drie dagen")
    hq_b, _ = await _mine(owner, leaf, "Twee dagen, vier keer")
    hq_c, _ = await _mine(owner, leaf, "Lang geleden")
    hq_d, d = await _mine(owner, leaf, "Net binnen het jaar")
    for days_ago in (100, 50, 1):
        await _buy(owner, user, hq_a, days_ago)
    for days_ago in (10, 10, 3, 3):
        await _buy(owner, user, hq_b, days_ago)
    for days_ago in (400, 380, 370, 2):
        await _buy(owner, user, hq_c, days_ago)
    for days_ago in (364, 200, 0):
        await _buy(owner, user, hq_d, days_ago)
    today = _today()
    async with user_session(user) as session:
        staples = await staple_products(session, [user], today)
        lines = await load_lines(session, [user], today - timedelta(days=364), today, user)
    assert staples == {a: 3, d: 3}
    assert set(regular_lines(lines)) == set(staples)
