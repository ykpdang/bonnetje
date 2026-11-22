"""Monthly budgets and the month's pace, through the API."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _group, _household, _line, _path, _product, _receipt, _user_id

from bonnetje.periods import AMSTERDAM, period_for


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def test_personal_budgets_round_trip(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    path = _path()
    await _product(owner, path)
    me = await _user_id(api_client)
    group = await _group(owner, me, "Snacks", "#ff0000", [])

    empty = (await api_client.get("/api/budgets", params={"scope": "me"})).json()
    assert empty == {"can_edit": True, "total_cents": None, "categories": []}

    body = {
        "total_cents": 50000,
        "categories": [
            {"key": f"ah:{path[0][0]}", "amount_cents": 8000},
            {"key": f"group:{group}", "amount_cents": 2000},
        ],
    }
    put = await api_client.put("/api/budgets", params={"scope": "me"}, json=body)
    assert put.status_code == 200
    assert put.json() == {
        "can_edit": True,
        "total_cents": 50000,
        "categories": [
            {"key": f"ah:{path[0][0]}", "name": path[0][1], "amount_cents": 8000},
            {"key": f"group:{group}", "name": "Snacks", "amount_cents": 2000},
        ],
    }

    replaced = await api_client.put(
        "/api/budgets", params={"scope": "me"}, json={"total_cents": 40000}
    )
    assert replaced.json() == {"can_edit": True, "total_cents": 40000, "categories": []}


async def test_household_budgets_shared_and_changed_by_owners(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben, stranger = await make_api_client(), await make_api_client(), await make_api_client()
    household = await _household(owner, await _user_id(anna), await _user_id(ben))
    scope = {"scope": f"household:{household}"}

    put = await anna.put("/api/budgets", params=scope, json={"total_cents": 60000})
    assert put.status_code == 200

    seen = (await ben.get("/api/budgets", params=scope)).json()
    assert seen == {"can_edit": False, "total_cents": 60000, "categories": []}
    refused = await ben.put("/api/budgets", params=scope, json={"total_cents": 1})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "not_owner"
    # Ben's own budget is separate from the household's.
    assert (await ben.get("/api/budgets", params={"scope": "me"})).json()["total_cents"] is None

    assert (await stranger.get("/api/budgets", params=scope)).status_code == 404


@pytest.mark.parametrize(
    "categories",
    [
        [{"key": "ah:1", "amount_cents": 0}],
        [{"key": "nope", "amount_cents": 100}],
        [{"key": "ah:5", "amount_cents": 100}, {"key": "ah:5", "amount_cents": 200}],
    ],
)
async def test_invalid_budgets_are_refused(
    api_client: httpx.AsyncClient, categories: list[dict[str, object]]
) -> None:
    response = await api_client.put(
        "/api/budgets", params={"scope": "me"}, json={"categories": categories}
    )
    assert response.status_code == 422


async def test_budget_category_must_be_a_top_level_or_own_group(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client(), await make_api_client()
    path = _path()
    await _product(owner, path)
    household = await _household(owner, await _user_id(anna), await _user_id(ben))
    bens_group = await _group(owner, await _user_id(ben), "Ben's", "#00ff00", [])
    annas_group = await _group(owner, await _user_id(anna), "Anna's", "#00ff00", [])

    async def put(scope: str, key: str) -> int:
        body = {"categories": [{"key": key, "amount_cents": 100}]}
        return (await anna.put("/api/budgets", params={"scope": scope}, json=body)).status_code

    assert await put("me", f"ah:{path[1][0]}") == 422
    assert await put("me", f"group:{bens_group}") == 422
    assert await put(f"household:{household}", f"group:{annas_group}") == 422
    assert await put(f"household:{household}", f"ah:{path[0][0]}") == 200


async def test_refused_keys_are_named_in_the_response(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna = await make_api_client()
    path = _path()
    await _product(owner, path)
    gone = "group:00000000-0000-4000-8000-000000000000"
    body = {
        "categories": [
            {"key": f"ah:{path[0][0]}", "amount_cents": 100},
            {"key": f"ah:{path[1][0]}", "amount_cents": 100},
            {"key": gone, "amount_cents": 100},
        ]
    }
    response = await anna.put("/api/budgets", params={"scope": "me"}, json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"
    assert response.json()["keys"] == [f"ah:{path[1][0]}", gone]


async def test_keys_are_stored_in_one_spelling(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna = await make_api_client()
    path = _path()
    await _product(owner, path)
    top = path[0][0]
    padded = {"categories": [{"key": f"ah:00{top}", "amount_cents": 100}]}
    response = await anna.put("/api/budgets", params={"scope": "me"}, json=padded)
    assert response.status_code == 200
    assert [c["key"] for c in response.json()["categories"]] == [f"ah:{top}"]
    twice = {
        "categories": [
            {"key": f"ah:{top}", "amount_cents": 100},
            {"key": f"ah:0{top}", "amount_cents": 200},
        ]
    }
    assert (await anna.put("/api/budgets", params={"scope": "me"}, json=twice)).status_code == 422


async def test_pace_of_the_current_month(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    path = _path()
    hq_id, _ = await _product(owner, path)
    me = await _user_id(api_client)
    now = datetime.now(UTC)
    receipt_id = await _receipt(owner, me, now, total=3000)
    await _line(owner, receipt_id, me, hq_id, amount=1200, share=-200)
    await api_client.put(
        "/api/budgets",
        params={"scope": "me"},
        json={
            "total_cents": 5000,
            "categories": [{"key": f"ah:{path[0][0]}", "amount_cents": 2000}],
        },
    )

    today = now.astimezone(AMSTERDAM).date()
    month = period_for("month", today)
    response = await api_client.get(
        "/api/budgets/pace", params={"scope": "me", "date": today.isoformat()}
    )
    assert response.status_code == 200
    pace = response.json()
    share = today.day / month.end.day
    expected = None if share < 0.1 else round(3000 / share)
    if today == month.end:
        assert pace["method"] == "complete"
    else:
        # A new user has no history, so spending is taken to be even over the month.
        assert pace["method"] == "linear"
        assert pace["projected_cents"] == expected
    assert pace["month_start"] == month.start.isoformat()
    assert pace["as_of"] == today.isoformat()
    assert pace["spent_cents"] == 3000
    assert pace["budget_cents"] == 5000
    [category] = pace["categories"]
    assert category["name"] == path[0][1]
    assert category["spent_cents"] == 1000
    assert category["budget_cents"] == 2000


async def test_pace_of_a_past_and_a_future_month(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    await _receipt(owner, me, datetime(2025, 3, 10, 12, tzinfo=UTC), total=4200)
    past = (
        await api_client.get("/api/budgets/pace", params={"scope": "me", "date": "2025-03-01"})
    ).json()
    assert (past["method"], past["spent_cents"], past["projected_cents"]) == (
        "complete",
        4200,
        4200,
    )
    assert past["budget_cents"] is None

    future = (
        await api_client.get("/api/budgets/pace", params={"scope": "me", "date": "2999-01-01"})
    ).json()
    assert (future["as_of"], future["projected_cents"], future["method"]) == (None, None, None)


async def test_pace_bad_date_is_invalid_request(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/budgets/pace", params={"scope": "me", "date": "2026-02-30"}
    )
    assert response.status_code == 422
