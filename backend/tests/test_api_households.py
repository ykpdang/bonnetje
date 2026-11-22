"""Households, members and invite links, through the API."""

import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import ClientFactory

CONFIRM = {"confirm": True}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _user_id(client: httpx.AsyncClient) -> UUID:
    return UUID((await client.get("/api/me")).json()["id"])


async def _create(client: httpx.AsyncClient, name: str = "Thuis") -> str:
    response = await client.post("/api/households", json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


async def _join(
    owner_client: httpx.AsyncClient, household_id: str, joiner: httpx.AsyncClient
) -> None:
    invite = await owner_client.post(f"/api/households/{household_id}/invites")
    token = invite.json()["url"].rsplit("/", 1)[1]
    response = await joiner.post(f"/api/invites/{token}/accept", json=CONFIRM)
    assert response.status_code == 200


async def _seed_line(owner: asyncpg.Connection, user_id: UUID) -> None:
    receipt_id = await owner.fetchval(
        "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents,"
        " discount_total_cents, stamps_cents) values ($1, $2, $3, 100, 0, 0) returning id",
        user_id,
        f"r-{uuid4()}",
        datetime(2026, 11, 21, 12, tzinfo=UTC),
    )
    await owner.execute(
        "insert into receipt_line (receipt_id, user_id, line_no, hq_id, name, quantity,"
        " amount_cents, deposit_cents, discount_share_cents)"
        " values ($1, $2, 1, 1, 'AH MELK', 1, 100, 0, 0)",
        receipt_id,
        user_id,
    )


async def test_create_household_makes_owner(api_client: httpx.AsyncClient) -> None:
    user_id = await _user_id(api_client)
    response = await api_client.post("/api/households", json={"name": "  Thuis  "})
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Thuis"
    [member] = body["members"]
    assert member["user_id"] == str(user_id)
    assert member["role"] == "owner"
    assert member["display_name"] == "Dev user"
    me = (await api_client.get("/api/me")).json()
    assert me["households"] == [{"id": body["id"], "name": "Thuis", "role": "owner"}]


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
async def test_household_name_is_validated(api_client: httpx.AsyncClient, name: str) -> None:
    response = await api_client.post("/api/households", json={"name": name})
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"


async def test_invite_and_accept(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    invite = await api_client.post(f"/api/households/{household_id}/invites")
    assert invite.status_code == 201
    url = invite.json()["url"]
    assert url.startswith("http://localhost:8000/invite/")
    token = url.rsplit("/", 1)[1]
    expires = datetime.fromisoformat(invite.json()["expires_at"])
    assert timedelta(days=6, hours=23) < expires - datetime.now(UTC) <= timedelta(days=7)
    stored = await owner.fetchval(
        "select token_hash from household_invite where household_id = $1", UUID(household_id)
    )
    assert stored == hashlib.sha256(token.encode()).hexdigest()
    assert token not in stored

    response = await other.post(f"/api/invites/{token}/accept", json=CONFIRM)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == household_id
    assert {m["display_name"]: m["role"] for m in body["members"]} == {
        "Dev user": "owner",
        "Bea": "member",
    }
    listed = (await api_client.get(f"/api/households/{household_id}")).json()
    assert len(listed["members"]) == 2
    me = (await other.get("/api/me")).json()
    assert me["households"] == [{"id": household_id, "name": "Thuis", "role": "member"}]


async def test_invite_single_use(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    first = await make_api_client("Bea")
    second = await make_api_client("Cas")
    household_id = await _create(api_client)
    invite = await api_client.post(f"/api/households/{household_id}/invites")
    token = invite.json()["url"].rsplit("/", 1)[1]
    assert (await first.post(f"/api/invites/{token}/accept", json=CONFIRM)).status_code == 200
    again = await second.post(f"/api/invites/{token}/accept", json=CONFIRM)
    assert again.status_code == 410
    assert again.json()["detail"] == "invite_invalid"


async def test_unknown_and_expired_invites_are_invalid(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    other = await make_api_client("Bea")
    assert (await other.post("/api/invites/nope/accept", json=CONFIRM)).status_code == 410
    household_id = await _create(api_client)
    invite = await api_client.post(f"/api/households/{household_id}/invites")
    await owner.execute(
        "update household_invite set expires_at = now() - interval '1 minute'"
        " where household_id = $1",
        UUID(household_id),
    )
    token = invite.json()["url"].rsplit("/", 1)[1]
    response = await other.post(f"/api/invites/{token}/accept", json=CONFIRM)
    assert response.status_code == 410
    assert response.json()["detail"] == "invite_invalid"


async def _invite_token(client: httpx.AsyncClient, household_id: str) -> str:
    invite = await client.post(f"/api/households/{household_id}/invites")
    return invite.json()["url"].rsplit("/", 1)[1]


async def test_preview_shows_household_and_inviter_without_joining(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client, "Thuis")
    token = await _invite_token(api_client, household_id)
    response = await other.get(f"/api/invites/{token}")
    assert response.status_code == 200
    assert response.json() == {"household_name": "Thuis", "inviter_name": "Dev user"}
    assert (await other.get("/api/me")).json()["households"] == []
    # The preview leaves the invite usable.
    assert (await other.post(f"/api/invites/{token}/accept", json=CONFIRM)).status_code == 200


async def test_preview_of_unknown_used_and_expired_invites(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    other = await make_api_client("Bea")
    unknown = await other.get("/api/invites/nope")
    assert unknown.status_code == 404
    household_id = await _create(api_client)
    used = await _invite_token(api_client, household_id)
    await other.post(f"/api/invites/{used}/accept", json=CONFIRM)
    response = await other.get(f"/api/invites/{used}")
    assert response.status_code == 410
    assert response.json()["detail"] == "invite_invalid"
    assert "Thuis" not in response.text
    expired = await _invite_token(api_client, household_id)
    await owner.execute(
        "update household_invite set expires_at = now() - interval '1 minute' where used_at is null"
    )
    assert (await other.get(f"/api/invites/{expired}")).status_code == 410


async def test_preview_is_counted_per_address(
    api_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    counted: list[str] = []

    async def count(key: str) -> None:
        counted.append(key)

    monkeypatch.setattr("bonnetje.throttle.slow_down", count)
    await api_client.get("/api/invites/nope")
    assert len(counted) == 1
    assert counted[0].startswith("ip:")


@pytest.mark.parametrize("body", [None, {}, {"confirm": False}])
async def test_accept_needs_confirmation(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, body: dict | None
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    token = await _invite_token(api_client, household_id)
    response = await other.post(f"/api/invites/{token}/accept", json=body)
    assert response.status_code == 422
    assert (await other.get("/api/me")).json()["households"] == []
    assert (await other.get(f"/api/invites/{token}")).status_code == 200


async def test_member_cannot_invite(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    response = await other.post(f"/api/households/{household_id}/invites")
    assert response.status_code == 403
    assert response.json()["detail"] == "not_owner"


async def test_member_cannot_rename_or_delete(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    renamed = await other.patch(f"/api/households/{household_id}", json={"name": "Mine"})
    assert renamed.status_code == 403
    assert renamed.json()["detail"] == "not_owner"
    deleted = await other.delete(f"/api/households/{household_id}")
    assert deleted.status_code == 403
    assert deleted.json()["detail"] == "not_owner"


async def test_owner_renames_and_deletes(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    await api_client.post(f"/api/households/{household_id}/invites")
    renamed = await api_client.patch(f"/api/households/{household_id}", json={"name": "Nieuw"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Nieuw"

    assert (await api_client.delete(f"/api/households/{household_id}")).status_code == 204
    assert (await api_client.get(f"/api/households/{household_id}")).status_code == 404
    assert (await other.get("/api/me")).json()["households"] == []
    assert (
        await owner.fetchval(
            "select count(*) from household_member where household_id = $1", UUID(household_id)
        )
        == 0
    )
    assert (
        await owner.fetchval(
            "select count(*) from household_invite where household_id = $1", UUID(household_id)
        )
        == 0
    )


async def test_non_member_gets_404(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    stranger = await make_api_client("Eve")
    household_id = await _create(api_client)
    user_id = await _user_id(api_client)
    path = f"/api/households/{household_id}"
    assert (await stranger.get(path)).status_code == 404
    assert (await stranger.patch(path, json={"name": "X"})).status_code == 404
    assert (await stranger.delete(path)).status_code == 404
    assert (await stranger.post(f"{path}/invites")).status_code == 404
    assert (await stranger.delete(f"{path}/members/{user_id}")).status_code == 404
    assert (await stranger.get(f"/api/households/{uuid4()}")).status_code == 404


async def test_member_leaves(api_client: httpx.AsyncClient, make_api_client: ClientFactory) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    other_id = await _user_id(other)
    response = await other.delete(f"/api/households/{household_id}/members/{other_id}")
    assert response.status_code == 204
    params = {"scope": f"household:{household_id}", "from": "2026-11-01", "to": "2026-11-30"}
    assert (await other.get("/api/lines", params=params)).status_code == 404
    assert (await other.get(f"/api/households/{household_id}")).status_code == 404
    assert len((await api_client.get(f"/api/households/{household_id}")).json()["members"]) == 1


async def test_last_owner_cannot_leave(api_client: httpx.AsyncClient) -> None:
    household_id = await _create(api_client)
    user_id = await _user_id(api_client)
    response = await api_client.delete(f"/api/households/{household_id}/members/{user_id}")
    assert response.status_code == 409
    assert response.json()["detail"] == "last_owner"


async def test_last_owner_cannot_leave_with_other_members(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    user_id = await _user_id(api_client)
    response = await api_client.delete(f"/api/households/{household_id}/members/{user_id}")
    assert response.status_code == 409
    assert response.json()["detail"] == "last_owner"


async def test_owner_removes_member(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    other_id = await _user_id(other)
    response = await api_client.delete(f"/api/households/{household_id}/members/{other_id}")
    assert response.status_code == 204
    assert (await other.get(f"/api/households/{household_id}")).status_code == 404
    again = await api_client.delete(f"/api/households/{household_id}/members/{other_id}")
    assert again.status_code == 404


async def test_member_cannot_remove_others(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    user_id = await _user_id(api_client)
    response = await other.delete(f"/api/households/{household_id}/members/{user_id}")
    assert response.status_code == 403
    assert response.json()["detail"] == "not_owner"


async def test_promote_then_owner_can_leave(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    user_id = await _user_id(api_client)
    other_id = await _user_id(other)
    path = f"/api/households/{household_id}/members"

    forbidden = await other.patch(f"{path}/{other_id}", json={"role": "owner"})
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "not_owner"

    promoted = await api_client.patch(f"{path}/{other_id}", json={"role": "owner"})
    assert promoted.status_code == 200
    assert {m["role"] for m in promoted.json()["members"]} == {"owner"}
    assert (await api_client.delete(f"{path}/{user_id}")).status_code == 204


async def test_demoting_last_owner_conflicts(api_client: httpx.AsyncClient) -> None:
    household_id = await _create(api_client)
    user_id = await _user_id(api_client)
    response = await api_client.patch(
        f"/api/households/{household_id}/members/{user_id}", json={"role": "member"}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "last_owner"


async def test_household_scope_combines_lines(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    other = await make_api_client("Bea")
    household_id = await _create(api_client)
    await _join(api_client, household_id, other)
    ids = [await _user_id(api_client), await _user_id(other)]
    for user_id in ids:
        await _seed_line(owner, user_id)
    params = {"scope": f"household:{household_id}", "from": "2026-11-21", "to": "2026-11-21"}
    lines = (await api_client.get("/api/lines", params=params)).json()
    assert {line["user_id"] for line in lines} == {str(user_id) for user_id in ids}
    mine = await api_client.get("/api/lines", params={**params, "scope": "me"})
    assert len(mine.json()) == 1


async def test_user_in_two_households(
    api_client: httpx.AsyncClient, make_api_client: ClientFactory
) -> None:
    bea = await make_api_client("Bea")
    cas = await make_api_client("Cas")
    first = await _create(api_client, "Eerste")
    second = await _create(bea, "Tweede")
    await _join(api_client, first, cas)
    await _join(bea, second, cas)
    await _join(bea, second, api_client)
    me = (await cas.get("/api/me")).json()
    assert {household["name"] for household in me["households"]} == {"Eerste", "Tweede"}
    mine = (await api_client.get("/api/me")).json()
    assert {household["name"] for household in mine["households"]} == {"Eerste", "Tweede"}
    # Only the second household has both Dev user and Bea; Cas is in both.
    members = (await cas.get(f"/api/households/{second}")).json()["members"]
    assert len(members) == 3
