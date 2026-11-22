"""GET /api/data-quality: what may be wrong or missing in the caller's data."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _line, _new_id, _nodes, _path, _product, _receipt, _user_id
from test_api_estimates import _estimate

AT = datetime(2026, 11, 10, 12, tzinfo=UTC)
LATER = datetime(2026, 11, 12, 9, tzinfo=UTC)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


TIME_KEYS = ("purchased_at", "found_at", "last_bought_at", "last_sync_at")


def _times(value: Any) -> Any:
    """Turn the timestamps of a response into datetimes, as the API may write UTC either way."""
    if isinstance(value, list):
        return [_times(item) for item in value]
    if isinstance(value, dict):
        return {
            key: datetime.fromisoformat(item)
            if key in TIME_KEYS and isinstance(item, str)
            else _times(item)
            for key, item in value.items()
        }
    return value


async def _quality(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/data-quality")
    assert response.status_code == 200, response.text
    return _times(response.json())


async def _buy(
    owner: asyncpg.Connection,
    user_id: UUID,
    hq_id: int,
    name: str,
    amount: int,
    at: datetime = AT,
    share: int = 0,
) -> None:
    receipt_id = await _receipt(owner, user_id, at)
    await _line(owner, receipt_id, user_id, hq_id, name=name, amount=amount, share=share)


async def _unparsed(
    owner: asyncpg.Connection,
    user_id: UUID,
    kind: str,
    ah_id: str,
    raw: dict[str, Any] | None,
    *,
    resolved: bool = False,
) -> None:
    await owner.execute(
        "insert into ah_unparsed (user_id, kind, ah_id, ah_format, raw, error, field_path,"
        " resolved_at) values ($1, $2, $3, 'receipt.gql.2', $4::jsonb, 'amount missing',"
        " 'posReceiptDetails.total', $5)",
        user_id,
        kind,
        ah_id,
        json.dumps(raw) if raw is not None else None,
        datetime.now(UTC) if resolved else None,
    )


async def test_empty_for_a_new_user(api_client: httpx.AsyncClient) -> None:
    assert await _quality(api_client) == {
        "unparsed": [],
        "uncategorized": [],
        "estimated": [],
        "unreconciled": [],
        "sync_warnings": [],
        "last_sync_at": None,
    }


async def test_requires_a_session(api_client: httpx.AsyncClient) -> None:
    api_client.cookies.clear()
    response = await api_client.get("/api/data-quality")
    assert response.status_code == 401


async def test_lists_own_open_unparsed_items_only(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    me, other = await make_api_client("Me"), await make_api_client("Other")
    me_id, other_id = await _user_id(me), await _user_id(other)
    await _household(owner, me_id, other_id)
    listed = {"list_item": {"id": "r-1", "dateTime": "2026-11-09T17:45:00Z"}, "detail": {}}
    await _unparsed(owner, me_id, "receipt", "r-1", listed)
    await _unparsed(owner, me_id, "receipt", "r-2", {"list_item": {"dateTime": "not a time"}})
    await _unparsed(owner, me_id, "product", "593687", {"product": {}})
    await _unparsed(owner, me_id, "receipt", "r-old", listed, resolved=True)
    await _unparsed(owner, other_id, "receipt", "r-theirs", listed)

    items = (await _quality(me))["unparsed"]

    by_id = {item["ah_id"]: item for item in items}
    assert set(by_id) == {"r-1", "r-2", "593687"}
    assert by_id["r-1"]["kind"] == "receipt"
    assert by_id["r-1"]["purchased_at"] == datetime(2026, 11, 9, 17, 45, tzinfo=UTC)
    assert by_id["r-1"]["format"] == "receipt.gql.2"
    assert by_id["r-1"]["field"] == "posReceiptDetails.total"
    assert by_id["r-1"]["error"] == "amount missing"
    assert by_id["r-1"]["found_at"] is not None
    assert by_id["r-2"]["purchased_at"] is None
    assert by_id["593687"]["kind"] == "product"
    assert by_id["593687"]["purchased_at"] is None
    # Newest first.
    assert [item["ah_id"] for item in items] == ["593687", "r-2", "r-1"]


async def test_sorts_products_into_uncategorized_and_estimated(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    me, partner, stranger = (
        await make_api_client("Me"),
        await make_api_client("Partner"),
        await make_api_client("Stranger"),
    )
    me_id, partner_id, stranger_id = (
        await _user_id(me),
        await _user_id(partner),
        await _user_id(stranger),
    )
    await _household(owner, me_id, partner_id)

    # A receipt text AH cannot resolve, with a suggestion from AH's search.
    unresolved = _new_id()
    suggested = _path()
    await _product(owner, suggested, "AH Bananen")
    await owner.execute(
        "insert into hq_suggestion (hq_id, query, searched_at, taxonomy_id, source_webshop_id,"
        " source_title, score) values ($1, 'BANAAN', now(), $2, 1, 'AH Bananen', 0.8)",
        unresolved,
        suggested[-1][0],
    )
    await _buy(owner, me_id, unresolved, "BANAAN", 150)
    await _buy(owner, partner_id, unresolved, "BANAAN", 100, at=LATER, share=-20)
    # A product AH gives no category, bought by the partner only.
    bare_hq, bare_webshop = await _product(owner, [], "Valess Crispy sticks")
    await _buy(owner, partner_id, bare_hq, "VALESS", 400)
    # A product with an estimated category.
    estimated_hq, estimated_webshop = await _product(owner, [], "Vega burger")
    estimate_path = [(_new_id(), "Vlees, vis, vega"), (_new_id(), "Vegaburgers")]
    await _estimate(owner, estimated_webshop, estimate_path, "Garden Gourmet burger")
    await _buy(owner, me_id, estimated_hq, "VEGA BURGER", 300)
    # A product with an AH category, one the caller fixed, and one only a stranger bought.
    categorized_hq, _ = await _product(owner, _path())
    await _buy(owner, me_id, categorized_hq, "MELK", 99)
    fixed_hq = _new_id()
    await _buy(owner, me_id, fixed_hq, "FIXED", 500)
    await owner.execute(
        "insert into line_override (user_id, hq_id, taxonomy_id) values ($1, $2, $3)",
        me_id,
        fixed_hq,
        suggested[-1][0],
    )
    await _buy(owner, stranger_id, _new_id(), "STRANGER", 700)

    found = await _quality(me)

    assert found["uncategorized"] == [
        {
            "hq_id": bare_hq,
            "webshop_id": bare_webshop,
            "name": "VALESS",
            "title": "Valess Crispy sticks",
            "reason": "no_category",
            "spent_cents": 400,
            "last_bought_at": AT,
            "suggestion": None,
        },
        {
            "hq_id": unresolved,
            "webshop_id": None,
            "name": "BANAAN",
            "title": None,
            "reason": "unresolved",
            "spent_cents": 230,
            "last_bought_at": LATER,
            "suggestion": {"path": _nodes(suggested), "title": "AH Bananen"},
        },
    ]
    assert found["estimated"] == [
        {
            "hq_id": estimated_hq,
            "webshop_id": estimated_webshop,
            "name": "VEGA BURGER",
            "title": "Vega burger",
            "path": _nodes(estimate_path),
            "source_title": "Garden Gourmet burger",
            "score": 0.95,
            "spent_cents": 300,
            "last_bought_at": AT,
        }
    ]

    # Someone outside the household sees only their own products.
    stranger_found = await _quality(stranger)
    assert [p["name"] for p in stranger_found["uncategorized"]] == ["STRANGER"]
    assert stranger_found["estimated"] == []


async def test_an_accepted_estimate_leaves_the_list(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me_id = await _user_id(api_client)
    hq_id, webshop_id = await _product(owner, [], "Vega burger")
    path = [(_new_id(), "Vlees, vis, vega"), (_new_id(), "Vegaburgers")]
    await _estimate(owner, webshop_id, path, "Garden Gourmet burger")
    await _buy(owner, me_id, hq_id, "VEGA BURGER", 300)
    assert [p["hq_id"] for p in (await _quality(api_client))["estimated"]] == [hq_id]

    response = await api_client.put(f"/api/overrides/{hq_id}", json={"taxonomy_id": path[-1][0]})
    assert response.status_code == 200, response.text

    assert (await _quality(api_client))["estimated"] == []


async def test_lists_own_receipts_that_do_not_add_up(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    me, partner = await make_api_client("Me"), await make_api_client("Partner")
    me_id, partner_id = await _user_id(me), await _user_id(partner)
    await _household(owner, me_id, partner_id)
    off = await _receipt(owner, me_id, AT, total=1250, store="AH Zuid")
    newer = await _receipt(owner, me_id, LATER, total=500, store=None)
    await _receipt(owner, me_id, AT, total=999)
    theirs = await _receipt(owner, partner_id, AT)
    for receipt_id, diff in ((off, 30), (newer, -5), (theirs, 10)):
        await owner.execute(
            "update receipt set reconcile_diff_cents = $2 where id = $1", receipt_id, diff
        )

    assert (await _quality(me))["unreconciled"] == [
        {
            "id": newer,
            "purchased_at": LATER,
            "store": None,
            "total_cents": 500,
            "diff_cents": -5,
        },
        {
            "id": off,
            "purchased_at": AT,
            "store": "AH Zuid",
            "total_cents": 1250,
            "diff_cents": 30,
        },
    ]
    assert [r["id"] for r in (await _quality(partner))["unreconciled"]] == [theirs]


async def test_splits_the_last_sync_warnings(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    me, partner = await make_api_client("Me"), await make_api_client("Partner")
    me_id, partner_id = await _user_id(me), await _user_id(partner)
    await _household(owner, me_id, partner_id)
    await owner.execute(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, last_sync_at,"
        " last_sync_warning) values ($1, 'a', 'r', $2,"
        " 'receipt.gql.2: address missing on 2 receipts; Offer refresh stopped: AH is down')",
        me_id,
        AT,
    )

    found = await _quality(me)
    assert found["sync_warnings"] == [
        "receipt.gql.2: address missing on 2 receipts",
        "Offer refresh stopped: AH is down",
    ]
    assert found["last_sync_at"] == AT
    # A co-member does not see the caller's account notes.
    assert (await _quality(partner))["sync_warnings"] == []
