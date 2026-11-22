"""The admin API for the app settings: what it lists, saves, locks and refuses."""

import httpx
import pytest
from conftest import ClientFactory, LocalUserFactory, normal_env, unique
from test_admin import PASSWORD, logged_in, owner_fetch

from bonnetje.api.app import create_app
from bonnetje.app_settings import EDITABLE
from bonnetje.config import get_settings

PATH = "/api/admin/app-settings"
SQL_ALL_NULL = "select * from instance_setting where " + " and ".join(
    f"{name} is null" for name in EDITABLE
)


@pytest.fixture
async def admin(
    clear_app_settings: None, make_client: ClientFactory, make_local_user: LocalUserFactory
) -> httpx.AsyncClient:
    return (await logged_in(make_client, make_local_user, admin=True))[0]


def entry(response: httpx.Response, name: str) -> dict:
    return next(row for row in response.json()["settings"] if row["name"] == name)


async def test_lists_every_setting(admin: httpx.AsyncClient) -> None:
    response = await admin.get(PATH)
    assert response.status_code == 200
    rows = response.json()["settings"]
    assert [row["name"] for row in rows] == list(EDITABLE)
    assert entry(response, "sync_hour") == {
        "name": "sync_hour",
        "env": "BONNETJE_SYNC_HOUR",
        "value": 6,
        "saved": None,
        "default": 6,
        "locked": False,
        "min": 0,
        "max": 23,
    }
    catalogue = entry(response, "catalogue_enabled")
    assert catalogue["value"] is True
    assert catalogue["min"] is None
    assert catalogue["max"] is None


async def test_saves_and_clears_a_value(admin: httpx.AsyncClient, owner_url: str) -> None:
    assert (await admin.patch(PATH, json={"session_days": 7})).status_code == 200
    response = await admin.patch(PATH, json={"sync_hour": 8})
    assert response.status_code == 200
    assert (entry(response, "sync_hour")["value"], entry(response, "sync_hour")["saved"]) == (8, 8)
    assert entry(response, "session_days")["saved"] == 7
    rows = await owner_fetch(owner_url, "select sync_hour, session_days from instance_setting")
    assert tuple(rows[0]) == (8, 7)

    cleared = await admin.patch(PATH, json={"sync_hour": None})
    assert entry(cleared, "sync_hour")["value"] == 6
    assert entry(cleared, "sync_hour")["saved"] is None
    assert entry(cleared, "session_days")["saved"] == 7
    assert (await admin.get(PATH)).json() == cleared.json()


@pytest.mark.parametrize(
    "body",
    [
        {"sync_hour": 24},
        {"sync_hour": -1},
        {"sync_hour": True},
        {"sync_hour": "8"},
        {"catalogue_requests_per_day": 1001},
        {"similar_requests_per_day": 0},
        {"assortment_requests_per_day": 2001},
        {"session_days": 0},
        {"notifications_max_targets": -1},
        {"catalogue_enabled": "yes"},
        {"catalogue_enabled": 1},
        {"setup_token": "x"},
    ],
)
async def test_bad_values_are_refused(admin: httpx.AsyncClient, owner_url: str, body: dict) -> None:
    response = await admin.patch(PATH, json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_request"
    assert await owner_fetch(owner_url, SQL_ALL_NULL)


@pytest.fixture
def sync_hour_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Equal to the default: setting the variable still locks the setting.
    monkeypatch.setenv("BONNETJE_SYNC_HOUR", "6")


async def test_env_variable_locks_a_setting(
    sync_hour_env: None, admin: httpx.AsyncClient, owner_url: str
) -> None:
    await owner_fetch(owner_url, "update instance_setting set sync_hour = 9")
    response = await admin.get(PATH)
    assert entry(response, "sync_hour")["locked"] is True
    assert entry(response, "sync_hour")["value"] == 6
    assert entry(response, "sync_hour")["saved"] == 9

    for value in (8, None):
        refused = await admin.patch(PATH, json={"sync_hour": value})
        assert refused.status_code == 409
        assert refused.json()["detail"] == "setting_locked"
        assert "BONNETJE_SYNC_HOUR" in refused.json()["message"]
    rows = await owner_fetch(owner_url, "select sync_hour from instance_setting")
    assert rows[0]["sync_hour"] == 9

    other = await admin.patch(PATH, json={"session_days": 5})
    assert other.status_code == 200


async def test_a_change_applies_at_once(admin: httpx.AsyncClient) -> None:
    assert (await admin.get("/api/notifications")).json()["enabled"] is True
    assert (await admin.patch(PATH, json={"notifications_enabled": False})).status_code == 200
    assert (await admin.get("/api/notifications")).json()["enabled"] is False


async def test_local_accounts_need_oidc_configured(
    clear_app_settings: None,
    app_db: None,
    monkeypatch: pytest.MonkeyPatch,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    normal_env(monkeypatch, oidc=False)
    app = create_app(get_settings())
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://spend.example",
        headers={"X-Requested-With": "bonnetje"},
    )
    name = unique("admin")
    await make_local_user(name, PASSWORD, admin=True, email=f"{name}@example.com")
    async with client:
        login = {"identifier": name, "password": PASSWORD}
        assert (await client.post("/auth/local/login", json=login)).status_code == 200
        response = await client.patch(PATH, json={"auth_local": False})
        assert response.status_code == 409
        assert response.json()["detail"] == "local_needs_oidc"
    assert await owner_fetch(owner_url, SQL_ALL_NULL)


async def test_admin_without_oidc_cannot_switch_local_accounts_off(
    admin: httpx.AsyncClient, owner_url: str
) -> None:
    response = await admin.patch(PATH, json={"auth_local": False})
    assert response.status_code == 409
    assert response.json()["detail"] == "admin_needs_oidc"
    assert await owner_fetch(owner_url, SQL_ALL_NULL)


async def test_admin_with_oidc_switches_local_accounts_off(
    clear_app_settings: None,
    make_client: ClientFactory,
    make_local_user: LocalUserFactory,
    owner_url: str,
) -> None:
    admin, user, _ = await logged_in(make_client, make_local_user, admin=True)
    await owner_fetch(
        owner_url,
        "update app_user set oidc_issuer = 'idp', oidc_subject = $2 where id = $1",
        user,
        unique("sub"),
    )
    off = await admin.patch(PATH, json={"auth_local": False})
    assert off.status_code == 200
    assert entry(off, "auth_local")["value"] is False
    assert (await admin.get("/auth/config")).json()["methods"] == ["oidc"]

    on = await admin.patch(PATH, json={"auth_local": True})
    assert on.status_code == 200
    assert entry(on, "auth_local")["value"] is True
