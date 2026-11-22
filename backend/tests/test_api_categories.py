"""Taxonomy, groups and overrides, through the API."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _line, _new_id, _path, _product, _receipt, _user_id


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _new_group(client: httpx.AsyncClient, name: str = "Zuivel") -> dict[str, object]:
    response = await client.post("/api/groups", json={"name": name, "color": "#aabbcc"})
    assert response.status_code == 201
    return response.json()


async def _node(owner: asyncpg.Connection, name: str = "Los") -> int:
    node_id = _new_id()
    await owner.execute("insert into taxonomy (id, name) values ($1, $2)", node_id, name)
    return node_id


async def _bought(
    owner: asyncpg.Connection, user_id: UUID, path: list[tuple[int, str]]
) -> tuple[int, int]:
    hq_id, _ = await _product(owner, path)
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 21, 12, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id)
    return hq_id, path[-1][0]


async def test_taxonomy_lists_paths_of_bought_products(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    me = await make_api_client("Me")
    mate = await make_api_client("Mate")
    stranger = await make_api_client("Stranger")
    me_id, mate_id, stranger_id = await _user_id(me), await _user_id(mate), await _user_id(stranger)
    await _household(owner, me_id, mate_id)
    mine, theirs, hidden = _path(), _path(), _path()
    await _bought(owner, me_id, mine)
    await _bought(owner, mate_id, theirs)
    await _bought(owner, stranger_id, hidden)
    group = await _new_group(me)
    assert (await me.put(f"/api/groups/{group['id']}/members/{mine[1][0]}")).status_code == 200

    response = await me.get("/api/taxonomy")

    assert response.status_code == 200
    nodes = {node["id"]: node for node in response.json()}
    assert set(nodes) == {node_id for node_id, _ in mine + theirs}
    assert nodes[mine[0][0]]["parent_id"] is None
    assert nodes[mine[1][0]] == {
        "id": mine[1][0],
        "name": "Melk",
        "parent_id": mine[0][0],
        "group_id": group["id"],
    }
    assert nodes[theirs[2][0]]["group_id"] is None


async def test_group_crud(api_client: httpx.AsyncClient) -> None:
    group = await _new_group(api_client, "  Ontbijt  ")
    assert group["name"] == "Ontbijt"
    assert group["taxonomy_ids"] == []

    patched = await api_client.patch(f"/api/groups/{group['id']}", json={"color": "#112233"})
    assert patched.json() == {**group, "color": "#112233"}
    assert (await api_client.get("/api/groups")).json() == [patched.json()]


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x"},
        {"name": "x", "color": "red"},
        {"name": "x", "color": "#abc"},
        {"name": "   ", "color": "#aabbcc"},
        {"name": "x" * 61, "color": "#aabbcc"},
    ],
)
async def test_group_create_rejects_bad_body(
    api_client: httpx.AsyncClient, body: dict[str, str]
) -> None:
    response = await api_client.post("/api/groups", json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"


async def test_add_member_moves_from_other_group(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    node = await _node(owner)
    group_a, group_b = await _new_group(api_client, "A"), await _new_group(api_client, "B")

    first = await api_client.put(f"/api/groups/{group_a['id']}/members/{node}")
    assert first.json()["taxonomy_ids"] == [node]
    second = await api_client.put(f"/api/groups/{group_b['id']}/members/{node}")
    assert second.json()["taxonomy_ids"] == [node]

    groups = {group["name"]: group for group in (await api_client.get("/api/groups")).json()}
    assert groups["A"]["taxonomy_ids"] == []
    assert groups["B"]["taxonomy_ids"] == [node]

    removed = await api_client.delete(f"/api/groups/{group_b['id']}/members/{node}")
    assert removed.status_code == 200
    assert removed.json()["taxonomy_ids"] == []


async def test_add_member_unknown_category(api_client: httpx.AsyncClient) -> None:
    group = await _new_group(api_client)
    response = await api_client.put(f"/api/groups/{group['id']}/members/{_new_id()}")
    assert response.status_code == 404
    assert response.json()["detail"] == "not_found"


async def test_delete_group_releases_members(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    node = await _node(owner)
    user_id = await _user_id(api_client)
    group = await _new_group(api_client)
    await api_client.put(f"/api/groups/{group['id']}/members/{node}")
    await api_client.put("/api/overrides/42", json={"group_id": group["id"]})

    assert (await api_client.delete(f"/api/groups/{group['id']}")).status_code == 204

    assert (await api_client.get("/api/groups")).json() == []
    assert (await api_client.get("/api/overrides")).json() == []
    left = await owner.fetchval(
        "select count(*) from category_group_member where user_id = $1", user_id
    )
    assert left == 0
    assert (await api_client.delete(f"/api/groups/{group['id']}")).status_code == 404


@pytest.mark.parametrize("body", [{}, {"group_id": None}, {"group_id": "x", "taxonomy_id": 1}])
async def test_override_requires_exactly_one(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, body: dict[str, object]
) -> None:
    group = await _new_group(api_client)
    if body.get("group_id") == "x":
        body = {"group_id": group["id"], "taxonomy_id": await _node(owner)}
    response = await api_client.put("/api/overrides/7", json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"


async def test_override_to_category_and_delete(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    node = await _node(owner)
    response = await api_client.put("/api/overrides/7", json={"taxonomy_id": node})
    assert response.json() == {"hq_id": 7, "group_id": None, "taxonomy_id": node}
    missing = await api_client.put("/api/overrides/7", json={"taxonomy_id": _new_id()})
    assert missing.status_code == 404

    group = await _new_group(api_client)
    switched = await api_client.put("/api/overrides/7", json={"group_id": group["id"]})
    assert switched.json() == {"hq_id": 7, "group_id": group["id"], "taxonomy_id": None}
    assert (await api_client.get("/api/overrides")).json() == [switched.json()]

    assert (await api_client.delete("/api/overrides/7")).status_code == 204
    assert (await api_client.get("/api/overrides")).json() == []


async def test_override_changes_line_group(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, _ = await _bought(owner, user_id, _path())
    group = await _new_group(api_client, "Mijn")

    response = await api_client.put(f"/api/overrides/{hq_id}", json={"group_id": group["id"]})
    assert response.status_code == 200

    lines = await api_client.get(
        "/api/lines", params={"scope": "me", "from": "2026-11-21", "to": "2026-11-21"}
    )
    [line] = lines.json()
    assert line["group"]["key"] == f"group:{group['id']}"
    assert line["group"]["name"] == "Mijn"


async def test_cannot_touch_other_users_group(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    mine, theirs = await make_api_client("Mine"), await make_api_client("Theirs")
    group = await _new_group(theirs)
    node = await _node(owner)
    gid = group["id"]

    responses = [
        await mine.patch(f"/api/groups/{gid}", json={"name": "Taken"}),
        await mine.delete(f"/api/groups/{gid}"),
        await mine.put(f"/api/groups/{gid}/members/{node}"),
        await mine.delete(f"/api/groups/{gid}/members/{node}"),
        await mine.put("/api/overrides/5", json={"group_id": gid}),
    ]

    for response in responses:
        assert response.status_code == 404
        assert response.json()["detail"] == "not_found"
    assert (await mine.get("/api/groups")).json() == []
    assert (await theirs.get("/api/groups")).json() == [group]
