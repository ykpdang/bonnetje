import json
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import respx
from sqlalchemy import func, select

from bonnetje.ah import client as client_module
from bonnetje.ah.device import ANDROID_DEVICES, IOS_DEVICES, DeviceProfile
from bonnetje.api.routes import ah_account as ah_account_route
from bonnetje.db.engine import user_session
from bonnetje.db.models import AhAccount, Receipt, SyncJob

TOKEN_URL = "https://api.ah.nl/mobile-auth/v1/auth/token"
CODE = "0123abcd-4567-89ab-cdef-0123456789ab"
TOKENS = {"access_token": "ACCESS-SECRET", "refresh_token": "REFRESH-SECRET", "expires_in": 600}
HEADERS = {"Content-Type": "application/json"}


async def _link(
    client: httpx.AsyncClient, text: str, platform: str | None = None
) -> httpx.Response:
    body = {"text": text} if platform is None else {"text": text, "platform": platform}
    return await client.post("/api/ah-account/link", json=body)


async def _user_id(client: httpx.AsyncClient) -> UUID:
    return UUID((await client.get("/api/me")).json()["id"])


async def test_status_not_linked(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/ah-account")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_linked"
    assert body["last_sync_at"] is None
    assert body["last_sync_error"] is None
    assert body["last_sync_warning"] is None
    assert body["sync"] == {"state": "idle", "done": 0, "total": None}
    assert body["platform"] is None
    assert "client_id=appie-ios&" in body["login_urls"]["ios"]
    assert "client_id=appie-android&" in body["login_urls"]["android"]


@respx.mock
async def test_link_with_pasted_text_queues_sync(api_client: httpx.AsyncClient) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    text = f'0:["$","div",null,{{"href":"appie://login-exit?code={CODE}"}}]'
    response = await _link(api_client, text)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["sync"]["state"] == "queued"
    assert "SECRET" not in response.text
    assert json.loads(route.calls.last.request.content)["code"] == CODE
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        assert await session.scalar(select(func.count()).select_from(SyncJob)) == 1


@respx.mock
async def test_link_with_bare_code(api_client: httpx.AsyncClient) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    response = await _link(api_client, f"  {CODE}\n")
    assert response.status_code == 200
    assert json.loads(route.calls.last.request.content)["code"] == CODE
    assert (await api_client.get("/api/ah-account")).json()["status"] == "ok"


@respx.mock
async def test_link_without_code(api_client: httpx.AsyncClient) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    response = await _link(api_client, "nothing useful here")
    assert response.status_code == 422
    assert response.json()["detail"] == "no_code_found"
    assert not route.called


@respx.mock
async def test_link_oversized_text(api_client: httpx.AsyncClient) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    response = await api_client.post(
        "/api/ah-account/link", content=json.dumps({"text": "x" * 3_000_000}), headers=HEADERS
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "payload_too_large"
    assert not route.called


@respx.mock
async def test_link_oversized_chunked_body(api_client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"x" * 1_000_000

    response = await api_client.post("/api/ah-account/link", content=chunks(), headers=HEADERS)
    assert response.status_code == 413


async def test_link_bad_body(api_client: httpx.AsyncClient) -> None:
    for content in (b"not json", b'{"other": 1}', b'{"text": 5}'):
        response = await api_client.post("/api/ah-account/link", content=content, headers=HEADERS)
        assert response.status_code == 422
        assert response.json()["detail"] == "invalid_request"


@respx.mock
async def test_link_exchange_fails(api_client: httpx.AsyncClient) -> None:
    respx.post(TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    response = await _link(api_client, CODE)
    assert response.status_code == 422
    assert response.json()["detail"] == "code_exchange_failed"
    assert (await api_client.get("/api/ah-account")).json()["status"] == "not_linked"


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(client_module, "MAX_JITTER_SECONDS", 0.0)


@pytest.mark.parametrize(
    "outage",
    [httpx.Response(503), httpx.Response(429), httpx.ConnectError("refused")],
    ids=["5xx", "429", "network"],
)
@respx.mock
async def test_link_ah_outage_is_unavailable(
    api_client: httpx.AsyncClient, no_backoff: None, outage: httpx.Response | Exception
) -> None:
    route = respx.post(TOKEN_URL).mock(side_effect=lambda request: _raise_or(outage))
    response = await _link(api_client, CODE)
    assert response.status_code == 503
    assert response.json() == {
        "detail": "ah_unavailable",
        "message": "AH is not reachable right now, try again in a few minutes",
    }
    assert route.call_count == client_module.EXCHANGE_ATTEMPTS
    assert (await api_client.get("/api/ah-account")).json()["status"] == "not_linked"


def _raise_or(outage: httpx.Response | Exception) -> httpx.Response:
    if isinstance(outage, Exception):
        raise outage
    return outage


@respx.mock
async def test_link_rejected_token_is_exchange_failure(
    api_client: httpx.AsyncClient, no_backoff: None
) -> None:
    respx.post(TOKEN_URL).respond(401, json={"reason": "INVALID_TOKEN"})
    response = await _link(api_client, CODE)
    assert response.status_code == 422
    assert response.json()["detail"] == "code_exchange_failed"


@respx.mock
async def test_pasted_text_never_persisted(api_client: httpx.AsyncClient, owner_url: str) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    marker = "PASTE-MARKER-123"
    response = await _link(api_client, f"{marker} appie://login-exit?code={CODE} {marker}")
    assert response.status_code == 200
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        columns = await conn.fetch(
            "select table_name, column_name from information_schema.columns"
            " where table_schema = 'public' and data_type in ('text', 'jsonb', 'json',"
            " 'character varying')"
        )
        for column in columns:
            found = await conn.fetchval(
                f'select count(*) from "{column["table_name"]}"'
                f' where "{column["column_name"]}"::text like $1',
                f"%{marker}%",
            )
            assert found == 0, (column["table_name"], column["column_name"])
    finally:
        await conn.close()


@respx.mock
async def test_relink_replaces_account_and_clears_error(
    api_client: httpx.AsyncClient,
) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    assert (await _link(api_client, CODE)).status_code == 200
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        assert account is not None
        account.status = "needs_relink"
        account.last_sync_error = "AH login expired"
    response = await _link(api_client, CODE)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["last_sync_error"] is None


@respx.mock
async def test_link_stores_the_profile_used_for_the_exchange(
    api_client: httpx.AsyncClient,
) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    assert (await _link(api_client, CODE)).status_code == 200
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        assert account is not None
        assert account.platform == "ios"
        assert account.device_model is not None and account.device_os is not None
        profile = DeviceProfile(account.device_model, account.device_os)
    assert profile.os_version in IOS_DEVICES[profile.model]
    sent = route.calls.last.request.headers
    assert sent["user-agent"] == profile.user_agent("9.28")
    assert sent["x-client-version"] == "9.28"


@respx.mock
async def test_relink_picks_a_new_profile(
    api_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    profiles = iter([DeviceProfile("iPhone15,2", "18.7"), DeviceProfile("iPhone17,3", "26.1")])
    monkeypatch.setattr(ah_account_route, "pick_device_profile", lambda platform: next(profiles))
    user_id = await _user_id(api_client)
    stored = []
    for _ in range(2):
        assert (await _link(api_client, CODE)).status_code == 200
        async with user_session(user_id) as session:
            account = await session.get(AhAccount, user_id)
            assert account is not None
            stored.append((account.device_model, account.device_os))
    assert stored == [("iPhone15,2", "18.7"), ("iPhone17,3", "26.1")]


@respx.mock
async def test_link_as_android_exchanges_with_the_android_client(
    api_client: httpx.AsyncClient,
) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    response = await _link(api_client, CODE, "android")
    assert response.status_code == 200
    assert response.json()["platform"] == "android"
    sent = route.calls.last.request
    assert json.loads(sent.content) == {"clientId": "appie-android", "code": CODE}
    assert sent.headers["x-client-name"] == "appie-android"
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        assert account is not None
        assert account.platform == "android"
        assert account.device_model is not None and account.device_os is not None
        profile = DeviceProfile(account.device_model, account.device_os, "android")
    assert profile.os_version in ANDROID_DEVICES[profile.model]
    assert sent.headers["user-agent"] == profile.user_agent("9.49.0")


@respx.mock
async def test_relink_with_another_platform_replaces_the_profile(
    api_client: httpx.AsyncClient,
) -> None:
    route = respx.post(TOKEN_URL).respond(200, json=TOKENS)
    assert (await _link(api_client, CODE)).json()["platform"] == "ios"
    assert json.loads(route.calls.last.request.content)["clientId"] == "appie-ios"
    assert (await _link(api_client, CODE, "android")).json()["platform"] == "android"
    assert json.loads(route.calls.last.request.content)["clientId"] == "appie-android"
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        assert account is not None
        assert account.platform == "android"
        assert account.device_model in ANDROID_DEVICES
    assert (await api_client.get("/api/ah-account")).json()["platform"] == "android"


async def test_link_with_unknown_platform_is_invalid(api_client: httpx.AsyncClient) -> None:
    response = await _link(api_client, CODE, "windows")
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"


@respx.mock
async def test_exchange_failure_hints_at_the_phone_type(api_client: httpx.AsyncClient) -> None:
    respx.post(TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    response = await _link(api_client, CODE, "android")
    assert response.status_code == 422
    assert response.json()["detail"] == "code_exchange_failed"
    assert "phone type" in response.json()["message"]


@respx.mock
async def test_unlink_keeps_receipts(api_client: httpx.AsyncClient, owner_url: str) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    await _link(api_client, CODE)
    user_id = await _user_id(api_client)
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "insert into receipt (user_id, ah_receipt_id, purchased_at, total_cents,"
            " discount_total_cents, stamps_cents) values ($1, $2, now(), 100, 0, 0)",
            user_id,
            f"r-{uuid4()}",
        )
    finally:
        await conn.close()
    response = await api_client.delete("/api/ah-account")
    assert response.status_code == 204
    assert (await api_client.get("/api/ah-account")).json()["status"] == "not_linked"
    async with user_session(user_id) as session:
        assert await session.scalar(select(func.count()).select_from(AhAccount)) == 0
        assert await session.scalar(select(func.count()).select_from(Receipt)) == 1


async def test_sync_not_linked(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/sync")
    assert response.status_code == 409
    assert response.json()["detail"] == "not_linked"


@respx.mock
async def test_sync_queues_job(api_client: httpx.AsyncClient) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    await _link(api_client, CODE)
    response = await api_client.post("/api/sync")
    assert response.status_code == 202
    assert response.json()["sync"]["state"] == "queued"


@respx.mock
async def test_sync_needs_relink(api_client: httpx.AsyncClient) -> None:
    respx.post(TOKEN_URL).respond(200, json=TOKENS)
    await _link(api_client, CODE)
    user_id = await _user_id(api_client)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        assert account is not None
        account.status = "needs_relink"
    response = await api_client.post("/api/sync")
    assert response.status_code == 409
    assert response.json()["detail"] == "not_linked"
