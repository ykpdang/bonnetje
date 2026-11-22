"""The notification routes: targets, settings and test requests."""

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from fake_apprise import FakeApprise
from test_api_data import _user_id

from bonnetje.config import get_settings
from bonnetje.crypto import decrypt

URL = "ntfy://very-secret-topic"


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


@pytest.fixture(autouse=True)
def _fake(fake_apprise: type[FakeApprise]) -> None:
    """Parse URLs with the fake, so no real Apprise plugin is involved."""


async def _add(client: httpx.AsyncClient, url: str = URL) -> httpx.Response:
    return await client.post("/api/notifications/targets", json={"url": url})


async def test_defaults(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/notifications")
    assert response.status_code == 200
    assert response.json() == {
        "enabled": True,
        "targets": [],
        "settings": {
            "notify_relink": True,
            "notify_sync_failing": True,
            "weekly_enabled": True,
            "monthly_enabled": False,
            "weekly_weekday": 0,
            "summary_hour": 8,
        },
    }


async def test_a_target_is_stored_encrypted_and_never_shown_again(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    added = await _add(api_client)
    assert added.status_code == 201
    target = added.json()
    assert target["kind"] == "ntfy" and target["test_pending"] is False
    listing = await api_client.get("/api/notifications")
    assert [t["id"] for t in listing.json()["targets"]] == [target["id"]]
    assert "very-secret-topic" not in added.text + listing.text

    stored = await owner.fetchval(
        "select url_enc from notification_target where id = $1", UUID(target["id"])
    )
    assert isinstance(stored, str) and "very-secret-topic" not in stored
    assert decrypt(stored) == URL


async def test_an_invalid_url_is_refused_without_repeating_it(
    api_client: httpx.AsyncClient,
) -> None:
    response = await _add(api_client, "ntfy://bad-tok3n-inside")
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_url"
    assert "tok3n" not in response.text
    assert (await _add(api_client, "   ")).status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "ntfy://topic xml://10.0.0.5/x",
        "ntfy://topic,rsyslog://10.0.0.5",
        "ntfy://topic\tntfy://other",
        "ntfy://topic\nntfy://other",
        "ntfy://topic, ntfy://other",
    ],
)
async def test_a_target_holds_one_url(api_client: httpx.AsyncClient, url: str) -> None:
    response = await _add(api_client, url)
    assert response.status_code == 422
    assert response.json()["detail"] == "one_url_per_target"
    assert (await api_client.get("/api/notifications")).json()["targets"] == []


@pytest.fixture
def three_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_NOTIFICATIONS_MAX_TARGETS", "3")
    get_settings.cache_clear()


async def test_the_default_limit_is_ten_targets(api_client: httpx.AsyncClient) -> None:
    for index in range(10):
        assert (await _add(api_client, f"ntfy://topic-{index}")).status_code == 201
    response = await _add(api_client, "ntfy://one-too-many")
    assert response.status_code == 409
    assert response.json()["detail"] == "too_many_targets"


async def test_the_limit_is_the_instance_setting(
    three_targets: None, api_client: httpx.AsyncClient
) -> None:
    for index in range(3):
        assert (await _add(api_client, f"ntfy://topic-{index}")).status_code == 201
    response = await _add(api_client, "ntfy://one-too-many")
    assert response.status_code == 409
    assert "3" in response.json()["message"]
    target = (await api_client.get("/api/notifications")).json()["targets"][0]["id"]
    await api_client.delete(f"/api/notifications/targets/{target}")
    assert (await _add(api_client, "ntfy://fits-again")).status_code == 201


@pytest.fixture
def unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_NOTIFICATIONS_MAX_TARGETS", "0")
    get_settings.cache_clear()


async def test_zero_means_no_limit(unlimited: None, api_client: httpx.AsyncClient) -> None:
    for index in range(15):
        assert (await _add(api_client, f"ntfy://topic-{index}")).status_code == 201


async def test_admins_have_no_limit(
    three_targets: None, api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    await owner.execute("update app_user set is_admin = true where id = $1", me)
    for index in range(5):
        assert (await _add(api_client, f"ntfy://topic-{index}")).status_code == 201


async def test_a_target_can_be_deleted_only_by_its_user(make_api_client: ClientFactory) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    target = (await _add(anna)).json()["id"]
    assert (await ben.delete(f"/api/notifications/targets/{target}")).status_code == 404
    assert (await ben.post(f"/api/notifications/targets/{target}/test")).status_code == 404
    assert (await ben.get("/api/notifications")).json()["targets"] == []
    assert (await anna.delete(f"/api/notifications/targets/{target}")).status_code == 204
    assert (await anna.get("/api/notifications")).json()["targets"] == []


async def test_a_test_is_requested_not_sent(
    api_client: httpx.AsyncClient, fake_apprise: type[FakeApprise]
) -> None:
    target = (await _add(api_client)).json()["id"]
    response = await api_client.post(f"/api/notifications/targets/{target}/test")
    assert response.status_code == 202
    assert response.json()["test_pending"] is True
    assert fake_apprise.sent == []
    listed = (await api_client.get("/api/notifications")).json()["targets"][0]
    assert listed["test_pending"] is True and listed["test_ok"] is None


async def test_settings_round_trip_and_validation(api_client: httpx.AsyncClient) -> None:
    body = {
        "notify_relink": False,
        "notify_sync_failing": True,
        "weekly_enabled": True,
        "monthly_enabled": True,
        "weekly_weekday": 4,
        "summary_hour": 19,
    }
    put = await api_client.put("/api/notifications/settings", json=body)
    assert put.status_code == 200
    assert put.json()["settings"] == body
    assert (await api_client.get("/api/notifications")).json()["settings"] == body
    for bad in ({"weekly_weekday": 7}, {"summary_hour": 24}, {"weekly_weekday": -1}):
        response = await api_client.put("/api/notifications/settings", json={**body, **bad})
        assert response.status_code == 422


async def _sent_long_ago(owner: asyncpg.Connection, user: UUID) -> bool:
    return bool(
        await owner.fetchval(
            "select weekly_sent_at < now() - interval '1 day' from notification_setting"
            " where user_id = $1",
            user,
        )
    )


async def test_changing_the_schedule_keeps_what_was_sent(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    """The worker decides from the periods covered, so a new time needs no reset."""
    me = await _user_id(api_client)
    current = (await api_client.get("/api/notifications")).json()["settings"]
    await owner.execute(
        "update notification_setting set weekly_sent_at = now() - interval '30 days',"
        " monthly_sent_at = now() - interval '30 days' where user_id = $1",
        me,
    )
    await api_client.put(
        "/api/notifications/settings", json={**current, "summary_hour": 20, "weekly_weekday": 3}
    )
    assert await _sent_long_ago(owner, me) is True


async def test_parallel_adds_cannot_pass_the_target_limit(
    api_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, owner: asyncpg.Connection
) -> None:
    app = api_client._transport.app  # type: ignore[attr-defined]
    monkeypatch.setattr(app.state.settings, "notifications_max_targets", 2)
    me = await _user_id(api_client)
    responses = await asyncio.gather(*(_add(api_client, f"ntfy://topic-{n}") for n in range(6)))
    assert sorted(r.status_code for r in responses) == [201, 201, 409, 409, 409, 409]
    count = await owner.fetchval("select count(*) from notification_target where user_id = $1", me)
    assert count == 2


async def test_changes_need_the_csrf_header_and_a_login(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post(
        "/api/notifications/targets", json={"url": URL}, headers={"X-Requested-With": ""}
    )
    assert response.status_code == 403
    api_client.cookies.clear()
    assert (await api_client.get("/api/notifications")).status_code == 401
    assert (await _add(api_client)).status_code == 401


@pytest.fixture
def switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_NOTIFICATIONS_ENABLED", "false")
    get_settings.cache_clear()


async def test_the_kill_switch_shows_and_refuses_tests(
    switched_off: None, api_client: httpx.AsyncClient
) -> None:
    assert (await api_client.get("/api/notifications")).json()["enabled"] is False
    target = (await _add(api_client)).json()["id"]
    response = await api_client.post(f"/api/notifications/targets/{target}/test")
    assert response.status_code == 409
    assert response.json()["detail"] == "notifications_disabled"
