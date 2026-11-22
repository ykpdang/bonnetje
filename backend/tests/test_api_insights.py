"""Deposits, personal inflation and the year review, through the API."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _line, _path, _product, _receipt, _user_id


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _with_payments(
    owner: asyncpg.Connection, receipt_id: int, payments: list[tuple[str, int]]
) -> None:
    """Give a receipt payment details, as the newest receipt format stores them."""
    extras = {
        "vat": [],
        "payments": [{"method": method, "amount_cents": cents} for method, cents in payments],
        "promotions": [],
        "stamps_quantity": 0,
    }
    await owner.execute(
        "update receipt set extras = $2::jsonb where id = $1", receipt_id, json.dumps(extras)
    )


def _day(month: int, day: int, year: int = 2026) -> datetime:
    return datetime(year, month, day, 11, tzinfo=UTC)


async def _bottle(
    owner: asyncpg.Connection,
    user: UUID,
    at: datetime,
    deposit: int,
    payments: list[tuple[str, int]] | None,
) -> None:
    receipt_id = await _receipt(owner, user, at)
    await _line(owner, receipt_id, user, 1, name="COLA", deposit=deposit)
    if payments is not None:
        await _with_payments(owner, receipt_id, payments)


async def test_deposits_paid_returned_and_still_out(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    # Before receipts listed payments: the deposit counts as paid, returns are unknown.
    await _bottle(owner, me, _day(1, 10), 100, None)
    await _bottle(owner, me, _day(3, 10), 50, [("PINNEN", 1000)])
    await _bottle(owner, me, _day(4, 10), 40, [("EMBALLAGE", 30), ("PINNEN", 900)])
    await _bottle(owner, me, _day(5, 10), 0, [("EMBALLAGE", 25), ("KOOPZEGELS", 52)])

    april = await api_client.get(
        "/api/deposits", params={"scope": "me", "from": "2026-04-01", "to": "2026-04-30"}
    )
    assert april.json() == {
        "paid_cents": 40,
        "returned_cents": 30,
        "balance_cents": 60,
        "tracked_since": "2026-03-10",
    }
    year = await api_client.get(
        "/api/deposits", params={"scope": "me", "from": "2026-01-01", "to": "2026-12-31"}
    )
    assert year.json()["paid_cents"] == 190
    assert year.json()["returned_cents"] == 55
    assert year.json()["balance_cents"] == 35

    january = await api_client.get(
        "/api/deposits", params={"scope": "me", "from": "2026-01-01", "to": "2026-01-31"}
    )
    assert january.json() == {
        "paid_cents": 100,
        "returned_cents": 0,
        "balance_cents": None,
        "tracked_since": "2026-03-10",
    }


async def test_deposits_without_payment_details(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    await _bottle(owner, me, _day(2, 10), 25, None)
    response = await api_client.get(
        "/api/deposits", params={"scope": "me", "from": "2026-01-01", "to": "2026-12-31"}
    )
    assert response.json() == {
        "paid_cents": 25,
        "returned_cents": 0,
        "balance_cents": None,
        "tracked_since": None,
    }


async def test_household_deposits_count_each_member_from_their_own_start(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client(), await make_api_client()
    a, b = await _user_id(anna), await _user_id(ben)
    household = await _household(owner, a, b)
    await _bottle(owner, a, _day(3, 1), 50, [("PINNEN", 100)])
    # Ben's receipts list no payments before June, so his March deposit is not in the balance.
    await _bottle(owner, b, _day(3, 1), 70, None)
    await _bottle(owner, b, _day(6, 1), 20, [("EMBALLAGE", 10)])
    response = await ben.get(
        "/api/deposits",
        params={"scope": f"household:{household}", "from": "2026-01-01", "to": "2026-12-31"},
    )
    assert response.json() == {
        "paid_cents": 140,
        "returned_cents": 10,
        "balance_cents": 60,
        "tracked_since": "2026-03-01",
    }


async def test_inflation_over_a_past_year(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    for n in range(10):
        hq_id, webshop_id = await _product(owner, [], title=f"Product {n}")
        for year, price in ((2024, 100), (2025, 110 if n else 200)):
            for month in (10, 12):
                receipt_id = await _receipt(owner, me, _day(month, 1, year))
                await _line(owner, receipt_id, me, hq_id, amount=price)
    response = await api_client.get(
        "/api/inflation", params={"scope": "me", "period": "year", "date": "2025-06-01"}
    )
    assert response.status_code == 200
    found = response.json()
    # Nine products 10% up and one doubled, all with the same spend a year earlier.
    assert found["change"] == pytest.approx(0.19)
    assert found["products"] == 10
    assert (found["current_from"], found["current_to"]) == ("2025-10-01", "2025-12-31")
    assert (found["base_from"], found["base_to"]) == ("2024-10-01", "2024-12-31")
    top = found["contributors"][0]
    assert (top["title"], top["unit"], top["before_cents"], top["now_cents"]) == (
        "Product 0",
        "l",
        100,
        200,
    )


async def test_inflation_without_enough_history_is_null(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/inflation", params={"scope": "me", "period": "month", "date": "2026-11-01"}
    )
    assert response.status_code == 200
    assert response.json() is None


async def test_inflation_bad_input(api_client: httpx.AsyncClient) -> None:
    bad_period = await api_client.get(
        "/api/inflation", params={"scope": "me", "period": "week", "date": "2026-11-01"}
    )
    bad_date = await api_client.get(
        "/api/inflation", params={"scope": "me", "period": "month", "date": "2026-13-01"}
    )
    other = await api_client.get(
        "/api/inflation",
        params={"scope": f"household:{UUID(int=1)}", "period": "month", "date": "2026-11-01"},
    )
    assert (bad_period.status_code, bad_date.status_code, other.status_code) == (422, 422, 404)


async def test_year_review(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    me = await _user_id(api_client)
    path = _path()
    hq_id, webshop_id = await _product(owner, path)
    first = await _receipt(owner, me, _day(2, 3, 2025), total=1200, discount_total=-100)
    await _line(owner, first, me, hq_id, amount=600, quantity=2)
    second = await _receipt(owner, me, _day(7, 8, 2025), total=800, stamps=50)
    await _line(owner, second, me, hq_id, amount=750, deposit=15)
    await _receipt(owner, me, _day(5, 5, 2024), total=999)

    response = await api_client.get("/api/year-review", params={"scope": "me", "year": 2025})
    assert response.status_code == 200
    review = response.json()
    assert review["total_cents"] == 2000
    assert review["receipt_count"] == 2
    assert review["average_receipt_cents"] == 1000
    assert review["bonus_cents"] == 100
    assert review["stamps_cents"] == 50
    assert review["deposit_paid_cents"] == 15
    assert review["deposit_returned_cents"] is None
    assert review["months"][1] == 1200 and review["months"][6] == 800
    assert review["top_by_spend"][0]["webshop_id"] == webshop_id
    assert review["top_by_spend"][0]["times_bought"] == 2
    assert review["categories"][0]["group"]["key"] == f"ah:{path[0][0]}"
    # Two days of purchases are too few to call a price rise.
    assert review["price_rises"] == []
    assert review["previous"]["total_cents"] == 999


async def test_year_review_needs_a_sensible_year(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/year-review", params={"scope": "me", "year": 99999})
    assert response.status_code == 422
