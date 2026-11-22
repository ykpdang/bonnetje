"""Sorting and filtering the receipts list, and the scope's stores."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _line, _new_id, _receipt, _user_id

NOVEMBER = {"from": "2026-11-01", "to": "2026-11-30"}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _seed(owner: asyncpg.Connection, user_id: UUID) -> dict[str, int]:
    """Three November receipts in two stores, with 1, 3 and 2 lines."""
    ids = {}
    for key, day, total, store, lines in (
        ("small", 2, 450, "AH Centrum, Amsterdam", 1),
        ("big", 9, 6120, "AH Zuid, Utrecht", 3),
        ("middle", 16, 2300, "AH Centrum, Amsterdam", 2),
    ):
        receipt_id = await _receipt(
            owner, user_id, datetime(2026, 11, day, 10, tzinfo=UTC), total=total, store=store
        )
        for line_no in range(1, lines + 1):
            await _line(owner, receipt_id, user_id, _new_id(), line_no=line_no)
        ids[key] = receipt_id
    return ids


async def _ids(client: httpx.AsyncClient, **params: Any) -> list[int]:
    response = await client.get("/api/receipts", params={"scope": "me", **NOVEMBER, **params})
    assert response.status_code == 200, response.text
    return [receipt["id"] for receipt in response.json()]


async def test_sorts(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    ids = await _seed(owner, await _user_id(api_client))
    small, big, middle = ids["small"], ids["big"], ids["middle"]

    assert await _ids(api_client) == [middle, big, small]
    assert await _ids(api_client, sort="date", order="asc") == [small, big, middle]
    assert await _ids(api_client, sort="total") == [big, middle, small]
    assert await _ids(api_client, sort="total", order="asc") == [small, middle, big]
    assert await _ids(api_client, sort="items") == [big, middle, small]
    # Store sorts A to Z by default, newest first within a store.
    assert await _ids(api_client, sort="store") == [middle, small, big]
    assert await _ids(api_client, sort="store", order="desc") == [big, middle, small]


async def test_total_filter_in_cents(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    ids = await _seed(owner, await _user_id(api_client))

    assert await _ids(api_client, min_total=2300) == [ids["middle"], ids["big"]]
    assert await _ids(api_client, max_total=2300) == [ids["middle"], ids["small"]]
    assert await _ids(api_client, min_total=1000, max_total=5000) == [ids["middle"]]


async def test_items_filter(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    ids = await _seed(owner, await _user_id(api_client))

    assert await _ids(api_client, min_items=2) == [ids["middle"], ids["big"]]
    assert await _ids(api_client, max_items=1) == [ids["small"]]
    assert await _ids(api_client, min_items=2, max_items=2) == [ids["middle"]]


async def test_store_filter(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    ids = await _seed(owner, await _user_id(api_client))

    assert await _ids(api_client, store="AH Zuid, Utrecht") == [ids["big"]]
    both = await _ids(api_client, store=["AH Zuid, Utrecht", "AH Centrum, Amsterdam"])
    assert both == [ids["middle"], ids["big"], ids["small"]]
    assert await _ids(api_client, store="AH Nergens") == []


async def test_filters_combine_with_the_days(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    ids = await _seed(owner, await _user_id(api_client))

    assert await _ids(
        api_client,
        **{"from": "2026-11-01", "to": "2026-11-10"},
        store="AH Centrum, Amsterdam",
        min_items=1,
    ) == [ids["small"]]


async def test_bad_filters_are_invalid_requests(api_client: httpx.AsyncClient) -> None:
    for params in (
        {"sort": "price"},
        {"order": "up"},
        {"min_items": -1},
        {"min_total": "a"},
        {"min_total": 500, "max_total": 100},
        {"min_items": 5, "max_items": 1},
    ):
        response = await api_client.get(
            "/api/receipts", params={"scope": "me", **NOVEMBER, **params}
        )
        assert response.status_code == 422, params


async def test_stores_of_the_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    partner = await make_api_client("Partner")
    stranger = await make_api_client("Stranger")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    household_id = await _household(owner, viewer_id, partner_id)
    at = datetime(2026, 11, 2, 10, tzinfo=UTC)
    await _receipt(owner, viewer_id, at, store="AH Zuid, Utrecht")
    await _receipt(owner, viewer_id, at, store="AH Zuid, Utrecht")
    await _receipt(owner, viewer_id, at, store=None)
    await _receipt(owner, partner_id, at, store="AH Centrum, Amsterdam")
    await _receipt(owner, await _user_id(stranger), at, store="AH Geheim, Delft")

    own = await viewer.get("/api/stores", params={"scope": "me"})
    assert own.status_code == 200
    assert own.json() == ["AH Zuid, Utrecht"]
    shared = await viewer.get("/api/stores", params={"scope": f"household:{household_id}"})
    assert shared.json() == ["AH Centrum, Amsterdam", "AH Zuid, Utrecht"]
    refused = await stranger.get("/api/stores", params={"scope": f"household:{household_id}"})
    assert refused.status_code == 404


async def test_receipt_filters_respect_the_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    partner = await make_api_client("Partner")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    household_id = await _household(owner, viewer_id, partner_id)
    at = datetime(2026, 11, 2, 10, tzinfo=UTC)
    mine = await _receipt(owner, viewer_id, at, store="AH Zuid, Utrecht", total=900)
    theirs = await _receipt(owner, partner_id, at, store="AH Zuid, Utrecht", total=800)

    assert await _ids(viewer, store="AH Zuid, Utrecht") == [mine]
    household = await _ids(
        viewer, scope=f"household:{household_id}", store="AH Zuid, Utrecht", sort="total"
    )
    assert household == [mine, theirs]
