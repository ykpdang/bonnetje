"""The user's own overview layout, through the API."""

import json
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _user_id

LAYOUT = {
    "version": 1,
    "widgets": [
        {"id": "categories", "visible": True},
        {"id": "summary", "visible": False},
        {"id": "a-widget-from-later", "visible": True},
    ],
}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for checking rows past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def test_nothing_saved_is_null(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/overview-layout")
    assert response.status_code == 200
    assert response.json() is None


async def test_save_replace_and_read_back(api_client: httpx.AsyncClient) -> None:
    saved = await api_client.put("/api/overview-layout", json=LAYOUT)
    assert saved.status_code == 200
    assert saved.json() == LAYOUT
    # Ids the server does not know are kept: the app decides which widgets exist.
    assert (await api_client.get("/api/overview-layout")).json() == LAYOUT

    second = {"version": 1, "widgets": [{"id": "findings", "visible": True}]}
    assert (await api_client.put("/api/overview-layout", json=second)).status_code == 200
    assert (await api_client.get("/api/overview-layout")).json() == second


async def test_each_user_has_their_own_layout_also_in_a_household(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    await _household(owner, await _user_id(anna), await _user_id(ben))
    await anna.put("/api/overview-layout", json=LAYOUT)
    assert (await ben.get("/api/overview-layout")).json() is None
    await ben.put("/api/overview-layout", json={"version": 1, "widgets": []})
    assert (await anna.get("/api/overview-layout")).json() == LAYOUT


@pytest.mark.parametrize(
    "body",
    [
        {"version": 2, "widgets": []},
        {"widgets": []},
        {"version": 1, "widgets": [{"id": "Summary", "visible": True}]},
        {"version": 1, "widgets": [{"id": "x" * 41, "visible": True}]},
        {"version": 1, "widgets": [{"id": "summary"}]},
        {"version": 1, "widgets": [{"id": "summary", "visible": True}] * 2},
        {"version": 1, "widgets": [{"id": f"w{n}", "visible": True} for n in range(51)]},
    ],
)
async def test_bad_layouts_are_refused(api_client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    response = await api_client.put("/api/overview-layout", json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"
    assert (await api_client.get("/api/overview-layout")).json() is None


async def test_saving_needs_the_csrf_header(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    response = await api_client.put(
        "/api/overview-layout", json=LAYOUT, headers={"X-Requested-With": ""}
    )
    assert response.status_code == 403
    me = await _user_id(api_client)
    assert await owner.fetchval("select count(*) from overview_layout where user_id = $1", me) == 0


async def test_deleting_the_layout_goes_back_to_the_default(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    await api_client.put("/api/overview-layout", json=LAYOUT)
    me = await _user_id(api_client)
    gone = await api_client.delete("/api/overview-layout")
    assert gone.status_code == 204
    assert (await api_client.get("/api/overview-layout")).json() is None
    assert await owner.fetchval("select count(*) from overview_layout where user_id = $1", me) == 0
    # Nothing saved: still fine.
    assert (await api_client.delete("/api/overview-layout")).status_code == 204
    # Without the CSRF header nothing is deleted.
    await api_client.put("/api/overview-layout", json=LAYOUT)
    refused = await api_client.delete("/api/overview-layout", headers={"X-Requested-With": ""})
    assert refused.status_code == 403
    assert await owner.fetchval("select count(*) from overview_layout where user_id = $1", me) == 1


async def test_a_layout_in_an_older_form_reads_as_none(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    await owner.execute(
        "insert into overview_layout (user_id, layout) values ($1, $2::jsonb)",
        me,
        json.dumps({"version": 0, "order": ["summary"]}),
    )
    assert (await api_client.get("/api/overview-layout")).json() is None
