"""Tags on receipts and excluding receipts: who may change them, and the tag list."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_api_data import _household, _receipt, _user_id

from bonnetje.db.engine import user_session

NOVEMBER = {"from": "2026-11-01", "to": "2026-11-30"}
AT = datetime(2026, 11, 2, 10, tzinfo=UTC)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _tag(owner: asyncpg.Connection, receipt_id: int, user_id: UUID, tag: str) -> None:
    await owner.execute(
        "insert into receipt_tag (receipt_id, user_id, tag) values ($1, $2, $3)",
        receipt_id,
        user_id,
        tag,
    )


async def _pair(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> tuple[httpx.AsyncClient, httpx.AsyncClient, UUID, UUID, UUID]:
    """Two clients in one household; return them, their user ids and the household."""
    viewer, partner = await make_api_client("Viewer"), await make_api_client("Partner")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    household = await _household(owner, viewer_id, partner_id)
    return viewer, partner, viewer_id, partner_id, household


# ---- row-level security ----


async def test_members_read_each_others_tags_but_only_the_owner_changes_them(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    _, _, viewer_id, partner_id, _ = await _pair(make_api_client, owner)
    theirs = await _receipt(owner, partner_id, AT)
    await _tag(owner, theirs, partner_id, "party")

    async with user_session(viewer_id) as s:
        read = (await s.execute(text("select tag from receipt_tag"))).scalars().all()
        deleted = (await s.execute(text("delete from receipt_tag returning tag"))).all()
        renamed = (await s.execute(text("update receipt_tag set tag = 'x' returning tag"))).all()
        excluded = (await s.execute(text("update receipt set excluded = true returning id"))).all()
    assert read == ["party"]
    assert deleted == renamed == excluded == []
    assert await owner.fetchval("select excluded from receipt where id = $1", theirs) is False

    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(viewer_id) as s:
            await s.execute(
                text("insert into receipt_tag (receipt_id, user_id, tag) values (:r, :u, 'x')"),
                {"r": theirs, "u": partner_id},
            )


async def test_a_tag_cannot_point_at_anothers_receipt(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    _, _, viewer_id, partner_id, _ = await _pair(make_api_client, owner)
    theirs = await _receipt(owner, partner_id, AT)

    with pytest.raises(IntegrityError):
        async with user_session(viewer_id) as s:
            await s.execute(
                text("insert into receipt_tag (receipt_id, user_id, tag) values (:r, :u, 'x')"),
                {"r": theirs, "u": viewer_id},
            )


async def test_strangers_see_no_tags(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client, stranger = await make_api_client("Owner"), await make_api_client("Stranger")
    user_id = await _user_id(client)
    receipt = await _receipt(owner, user_id, AT)
    await _tag(owner, receipt, user_id, "party")

    async with user_session(await _user_id(stranger)) as s:
        assert (await s.execute(text("select count(*) from receipt_tag"))).scalar_one() == 0


async def test_a_tag_is_trimmed_short_and_once_per_receipt(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    receipt = await _receipt(owner, user_id, AT)
    await _tag(owner, receipt, user_id, "Party")
    for bad in (" party", "", "x" * 41, "PARTY"):
        with pytest.raises(asyncpg.IntegrityConstraintViolationError):
            await _tag(owner, receipt, user_id, bad)


# ---- changing tags and the excluded flag ----


async def test_owner_sets_tags_and_excludes(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    receipt = await _receipt(owner, user_id, AT)

    response = await api_client.patch(
        f"/api/receipts/{receipt}",
        json={"tags": ["  for   work ", "party", "Party"], "excluded": True},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"excluded": True, "tags": ["for work", "party"]}
    detail = (await api_client.get(f"/api/receipts/{receipt}")).json()
    assert detail["tags"] == ["for work", "party"]
    assert detail["excluded"] is True

    # A field left out stays as it is.
    tags_only = await api_client.patch(f"/api/receipts/{receipt}", json={"tags": ["party"]})
    assert tags_only.json() == {"excluded": True, "tags": ["party"]}
    flag_only = await api_client.patch(f"/api/receipts/{receipt}", json={"excluded": False})
    assert flag_only.json() == {"excluded": False, "tags": ["party"]}
    cleared = await api_client.patch(f"/api/receipts/{receipt}", json={"tags": []})
    assert cleared.json() == {"excluded": False, "tags": []}


async def test_a_new_tag_takes_the_spelling_the_owner_used_before(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    first, second = await _receipt(owner, user_id, AT), await _receipt(owner, user_id, AT)
    await api_client.patch(f"/api/receipts/{first}", json={"tags": ["Verjaardag Oma"]})

    response = await api_client.patch(f"/api/receipts/{second}", json={"tags": ["verjaardag oma"]})

    assert response.json()["tags"] == ["Verjaardag Oma"]


async def test_bad_tags_are_invalid_requests(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    receipt = await _receipt(owner, await _user_id(api_client), AT)
    for body in (
        {"tags": ["   "]},
        {"tags": ["x" * 41]},
        {"tags": ["a" + chr(0) + "b"]},
        {"tags": ["a" + chr(10) + "b"]},
        {"tags": [f"tag {n}" for n in range(11)]},
        {"excluded": "maybe"},
    ):
        response = await api_client.patch(f"/api/receipts/{receipt}", json=body)
        assert response.status_code == 422, body


async def test_two_saves_at_once_both_succeed(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    receipt = await _receipt(owner, await _user_id(api_client), AT)

    responses = await asyncio.gather(
        *(api_client.patch(f"/api/receipts/{receipt}", json={"tags": ["party"]}) for _ in range(6))
    )

    assert [r.status_code for r in responses] == [200] * 6
    assert responses[0].json()["tags"] == ["party"]


async def test_a_member_cannot_change_anothers_receipt(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer, partner, _, partner_id, household = await _pair(make_api_client, owner)
    theirs = await _receipt(owner, partner_id, AT)
    await partner.patch(f"/api/receipts/{theirs}", json={"tags": ["party"]})

    refused = await viewer.patch(f"/api/receipts/{theirs}", json={"excluded": True, "tags": []})

    assert refused.status_code == 403
    assert refused.json()["detail"] == "not_owner"
    shared = (
        await viewer.get("/api/receipts", params={"scope": f"household:{household}", **NOVEMBER})
    ).json()
    assert [(r["id"], r["tags"], r["excluded"]) for r in shared] == [(theirs, ["party"], False)]
    assert (await viewer.get(f"/api/receipts/{theirs}")).json()["tags"] == ["party"]


async def test_a_stranger_gets_not_found(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client, stranger = await make_api_client("Owner"), await make_api_client("Stranger")
    receipt = await _receipt(owner, await _user_id(client), AT)

    response = await stranger.patch(f"/api/receipts/{receipt}", json={"excluded": True})

    assert response.status_code == 404
    missing = await client.patch("/api/receipts/999999999999", json={"excluded": True})
    assert missing.status_code == 404


# ---- the tag list and the tag filter ----


async def test_tag_list_counts_receipts_per_scope(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer, partner, viewer_id, partner_id, household = await _pair(make_api_client, owner)
    stranger = await make_api_client("Stranger")
    mine = [await _receipt(owner, viewer_id, AT) for _ in range(3)]
    theirs = await _receipt(owner, partner_id, AT)
    await viewer.patch(f"/api/receipts/{mine[0]}", json={"tags": ["party", "work"]})
    await viewer.patch(f"/api/receipts/{mine[1]}", json={"tags": ["work"]})
    await viewer.patch(f"/api/receipts/{mine[2]}", json={"tags": ["Work"]})
    await partner.patch(f"/api/receipts/{theirs}", json={"tags": ["holiday", "party"]})

    own = (await viewer.get("/api/tags", params={"scope": "me"})).json()
    assert own == [{"tag": "work", "receipts": 3}, {"tag": "party", "receipts": 1}]
    shared = (await viewer.get("/api/tags", params={"scope": f"household:{household}"})).json()
    assert shared == [
        {"tag": "work", "receipts": 3},
        {"tag": "party", "receipts": 2},
        {"tag": "holiday", "receipts": 1},
    ]
    refused = await stranger.get("/api/tags", params={"scope": f"household:{household}"})
    assert refused.status_code == 404
    assert (await stranger.get("/api/tags", params={"scope": "me"})).json() == []


async def test_receipts_filter_by_any_of_some_tags(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    party, work, plain = [await _receipt(owner, user_id, AT) for _ in range(3)]
    await api_client.patch(f"/api/receipts/{party}", json={"tags": ["party"]})
    await api_client.patch(f"/api/receipts/{work}", json={"tags": ["for work"], "excluded": True})

    async def ids(**params: str | list[str]) -> set[int]:
        response = await api_client.get(
            "/api/receipts", params={"scope": "me", **NOVEMBER, **params}
        )
        assert response.status_code == 200, response.text
        return {receipt["id"] for receipt in response.json()}

    assert await ids() == {party, plain}
    assert await ids(excluded="include") == {party, work, plain}
    assert await ids(tag="PARTY") == {party}
    assert await ids(tag=["party", "for work"], excluded="include") == {party, work}
    assert await ids(tag=["party", "for work"]) == {party}
    assert await ids(tag="party", excluded="only") == set()
    assert await ids(tag="for work", excluded="only") == {work}
    assert await ids(tag="nothing", excluded="include") == set()
    bad = await api_client.get(
        "/api/receipts", params={"scope": "me", **NOVEMBER, "excluded": "none"}
    )
    assert bad.status_code == 422
