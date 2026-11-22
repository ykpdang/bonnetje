"""My store: choosing it, finding it at AH, and what the pages say about it."""

import json
import secrets
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
import respx
from conftest import ClientFactory
from test_api_alternatives import _buy, _cat, _get, _ids, _leaf, _milk_shelf, _mine, _user_id
from test_api_data import _household

from bonnetje.crypto import encrypt

GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
MARKTPLEIN = {
    "id": 1001,
    "name": "Amsterdam Marktplein",
    "storeType": "REGULAR",
    "address": {
        "street": "Marktplein",
        "houseNumber": "2",
        "houseNumberExtra": None,
        "postalCode": "1012AB",
        "city": "Amsterdam",
    },
}
CENTRUM = {**MARKTPLEIN, "id": 1301, "name": "Amsterdam Centrum", "address": {"city": "Amsterdam"}}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


@pytest.fixture(autouse=True)
async def anonymous_session(api_client: httpx.AsyncClient, owner: asyncpg.Connection) -> None:
    """A valid anonymous session, so a search asks AH once and takes no lock."""
    await owner.execute("delete from ah_anonymous_session")
    await owner.execute(
        "insert into ah_anonymous_session (id, access_token_enc, refresh_token_enc,"
        " access_expires_at, platform, device_model, device_os, installation_id)"
        " values (true, $1, $2, $3, 'ios', 'iPhone15,2', '18.7', 'i')",
        encrypt("anon-access"),
        encrypt("anon-refresh"),
        datetime.now(UTC) + timedelta(days=2),
    )


class FakeAH:
    """Answers store searches and store details; records each request."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.stores: list[dict[str, Any]] = [MARKTPLEIN, CENTRUM]
        self.down = False
        self.requests: list[httpx.Request] = []
        self.router = router
        router.post(GRAPHQL_URL).mock(side_effect=self._graphql)

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        body = json.loads(request.content)
        if "storesSearch" in body["query"]:
            return httpx.Response(200, json={"data": {"storesSearch": {"result": self.stores}}})
        wanted = body["variables"]["id"]
        found = next((store for store in self.stores if store["id"] == wanted), None)
        return httpx.Response(200, json={"data": {"storesInformation": found}})


@pytest.fixture
def ah(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAH]:
    from bonnetje.ah import client as client_module

    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    with respx.mock(assert_all_called=False) as router:
        yield FakeAH(router)


def _switch_off(client: httpx.AsyncClient) -> None:
    """Switch "my store" off in the app the client talks to."""
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    app: Any = transport.app
    app.state.settings = app.state.settings.model_copy(update={"assortment_requests_per_day": 0})


async def _choose(client: httpx.AsyncClient, store_id: int) -> httpx.Response:
    return await client.put("/api/store", json={"store_id": store_id})


async def _status(owner: asyncpg.Connection, store_id: int, webshop_id: int, status: str) -> None:
    # Other test files empty the store table, so the store is not left over from them.
    await owner.execute(
        "insert into ah_store (id, fetched_at) values ($1, now()) on conflict do nothing",
        store_id,
    )
    await owner.execute(
        "insert into store_assortment (store_id, webshop_id, status, checked_at)"
        " values ($1, $2, $3, '2026-11-20T08:00:00Z')"
        " on conflict (store_id, webshop_id) do update set status = excluded.status",
        store_id,
        webshop_id,
        status,
    )


async def test_a_user_finds_chooses_and_clears_their_store(
    api_client: httpx.AsyncClient, ah: FakeAH
) -> None:
    assert (await api_client.get("/api/store")).json() == {"available": True, "store": None}

    found = await api_client.get("/api/store/search", params={"q": "1012 ab"})

    assert found.status_code == 200, found.text
    assert [store["id"] for store in found.json()] == [1001, 1301]
    assert found.json()[0] == {
        "id": 1001,
        "name": "Amsterdam Marktplein",
        "street": "Marktplein",
        "house_number": "2",
        "house_number_extra": None,
        "postal_code": "1012AB",
        "city": "Amsterdam",
    }
    [request] = ah.requests
    assert json.loads(request.content)["variables"] == {"postalCode": "1012AB"}
    assert request.headers["authorization"] == "Bearer anon-access"

    chosen = await _choose(api_client, 1001)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["store"]["street"] == "Marktplein"
    # A store the search listed needs no second question to AH.
    assert len(ah.requests) == 1
    assert (await api_client.get("/api/store")).json()["store"]["id"] == 1001

    assert (await api_client.delete("/api/store")).status_code == 204
    assert (await api_client.get("/api/store")).json()["store"] is None


async def test_a_search_renews_an_expiring_anonymous_session_first(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, ah: FakeAH
) -> None:
    await owner.execute("update ah_anonymous_session set access_expires_at = now()")
    refresh = ah.router.post(REFRESH_URL).respond(
        200, json={"access_token": "renewed", "refresh_token": "r2", "expires_in": 86400 * 7}
    )

    found = await api_client.get("/api/store/search", params={"q": "1012AB"})

    assert found.status_code == 200, found.text
    assert refresh.call_count == 1
    assert ah.requests[-1].headers["authorization"] == "Bearer renewed"


async def test_a_store_no_search_listed_is_asked_of_ah_once(
    api_client: httpx.AsyncClient, ah: FakeAH
) -> None:
    store_id = 100000 + secrets.randbelow(800000)
    ah.stores = [{**MARKTPLEIN, "id": store_id, "name": "Amsterdam Noord"}]
    assert (await _choose(api_client, store_id)).json()["store"]["name"] == "Amsterdam Noord"
    assert len(ah.requests) == 1
    assert "storesInformation" in json.loads(ah.requests[0].content)["query"]
    assert (await _choose(api_client, store_id)).status_code == 200
    assert len(ah.requests) == 1

    missing = await _choose(api_client, 999999)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "not_found"


async def test_ah_being_down_or_the_feature_off_is_reported(
    api_client: httpx.AsyncClient, ah: FakeAH
) -> None:
    ah.down = True
    down = await api_client.get("/api/store/search", params={"q": "Amsterdam"})
    assert down.status_code == 503
    assert down.json()["detail"] == "ah_unavailable"
    assert (await api_client.get("/api/store/search", params={"q": "--"})).status_code == 422

    _switch_off(api_client)
    off = await api_client.get("/api/store/search", params={"q": "Amsterdam"})
    assert off.status_code == 409
    assert off.json()["detail"] == "stores_off"
    assert (await _choose(api_client, 1001)).status_code == 409
    assert (await api_client.get("/api/store")).json() == {"available": False, "store": None}


async def test_the_product_page_says_whether_the_viewers_store_carries_it(
    make_api_client: ClientFactory, owner: asyncpg.Connection, ah: FakeAH
) -> None:
    me, partner = await make_api_client("me"), await make_api_client("partner")
    household = await _household(owner, await _user_id(me), await _user_id(partner))
    await me.get("/api/store/search", params={"q": "1012AB"})
    leaf = await _leaf(owner)
    _, carried = await _cat(owner, leaf, "Melk")
    _, elsewhere = await _cat(owner, leaf, "Vla")
    _, unknown = await _cat(owner, leaf, "Kwark")
    await _status(owner, 1001, carried, "IN_ASSORTMENT")
    await _status(owner, 1001, elsewhere, "NOT_IN_ASSORTMENT")

    # Without a store nothing is claimed.
    assert (await _get(me, f"/api/products/{carried}"))["store"] is None

    await _choose(me, 1001)
    shown = (await _get(me, f"/api/products/{carried}"))["store"]
    assert shown["in_store"] is True
    assert shown["checked_at"].startswith("2026-11-20T08:00:00")
    assert shown["store"]["street"] == "Marktplein"
    assert (await _get(me, f"/api/products/{elsewhere}"))["store"]["in_store"] is False
    assert (await _get(me, f"/api/products/{unknown}"))["store"] is None

    # In the household scope each member sees their own store: the partner chose none.
    scope = f"household:{household}"
    assert (await _get(me, f"/api/products/{carried}", scope=scope))["store"]["in_store"]
    assert (await _get(partner, f"/api/products/{carried}", scope=scope))["store"] is None

    _switch_off(me)
    assert (await _get(me, f"/api/products/{carried}"))["store"] is None


async def test_alternatives_the_store_does_not_carry_are_marked_and_come_last(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, ah: FakeAH
) -> None:
    ids = await _milk_shelf(owner, await _user_id(api_client))
    await api_client.get("/api/store/search", params={"q": "1012AB"})
    await _choose(api_client, 1001)
    await _status(owner, 1001, ids["boer"], "NOT_IN_ASSORTMENT")
    await _status(owner, 1001, ids["merk"], "IN_ASSORTMENT")
    await _status(owner, 1001, ids["choco"], "NOT_IN_ASSORTMENT")

    body = await _get(api_client, "/api/alternatives/cheaper")

    [item] = body["items"]
    # Boer is cheaper but not in the store, so it follows Merk; nothing is hidden.
    assert _ids(item["alternatives"]) == [ids["merk"], ids["boer"]]
    assert [alt["in_store"] for alt in item["alternatives"]] == [True, False]
    assert _ids(item["others"]) == [ids["drank"], ids["vla"], ids["choco"]]
    assert [alt["in_store"] for alt in item["others"]] == [None, None, False]


async def test_the_lists_can_show_only_products_in_my_store(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, ah: FakeAH
) -> None:
    user = await _user_id(api_client)
    leaf = await _leaf(owner)
    _, carried = await _cat(owner, leaf, "Store melk")
    _, elsewhere = await _cat(owner, leaf, "Store vla")
    milk_hq, milk_id = await _mine(owner, leaf, "Store karnemelk")
    other_hq, _ = await _mine(owner, leaf, "Store yoghurt")
    await _buy(owner, user, milk_hq, 3)
    await _buy(owner, user, other_hq, 3)
    for webshop_id, status in [
        (carried, "IN_ASSORTMENT"),
        (elsewhere, "NOT_IN_ASSORTMENT"),
        (milk_id, "IN_ASSORTMENT"),
    ]:
        await _status(owner, 1001, webshop_id, status)

    catalogue = {"q": "store", "taxonomy_id": leaf, "in_store": "true"}
    # Without a store, "in my store" lists nothing.
    assert (await _get(api_client, "/api/catalogue/products", **catalogue))["total"] == 0

    await api_client.get("/api/store/search", params={"q": "1012AB"})
    await _choose(api_client, 1001)
    listed = await _get(api_client, "/api/catalogue/products", **catalogue)
    assert [item["webshop_id"] for item in listed["items"]] == [carried]
    everything = await _get(api_client, "/api/catalogue/products", q="store", taxonomy_id=leaf)
    assert everything["total"] == 2

    bought = await _get(api_client, "/api/products", q="store", in_store="true")
    assert [item["webshop_id"] for item in bought["items"]] == [milk_id]
    assert (await _get(api_client, "/api/products", q="store"))["total"] == 2
