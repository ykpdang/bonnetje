"""The settings in force: env variables, values saved on the Admin page, and defaults."""

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import httpx
import pytest
from conftest import ClientFactory, LocalUserFactory, unique

from bonnetje import app_settings, throttle
from bonnetje.api.auth import SESSION_COOKIE
from bonnetje.app_settings import (
    EDITABLE,
    SavedSettings,
    effective,
    env_name,
    limits,
    load_saved,
    locked_names,
)
from bonnetje.config import Settings

PASSWORD = "a quiet orange bicycle"


class FakeClock:
    """A monotonic clock that moves only when told to."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def owner_execute(owner_url: str, sql: str) -> None:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def test_editable_names() -> None:
    assert EDITABLE == (
        "sync_hour",
        "notifications_enabled",
        "notifications_allow_private",
        "notifications_max_targets",
        "catalogue_enabled",
        "catalogue_interval_days",
        "catalogue_requests_per_day",
        "similar_requests_per_day",
        "assortment_requests_per_day",
        "session_days",
        "auth_local",
    )
    assert env_name("sync_hour") == "BONNETJE_SYNC_HOUR"


def test_nothing_is_locked_by_default() -> None:
    assert locked_names(Settings()) == frozenset()


def test_env_value_equal_to_default_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_SYNC_HOUR", "6")
    assert locked_names(Settings()) == {"sync_hour"}


def test_dotenv_value_locks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("BONNETJE_SESSION_DAYS=30\n")
    monkeypatch.setitem(Settings.model_config, "env_file", str(path))
    assert "session_days" in locked_names(Settings())


def test_limits() -> None:
    assert limits("sync_hour") == (0, 23)
    assert limits("notifications_max_targets") == (0, None)
    assert limits("catalogue_enabled") == (None, None)


def test_env_beats_saved_beats_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert effective(Settings(), {}).sync_hour == 6
    assert effective(Settings(), {"sync_hour": 9}).sync_hour == 9
    monkeypatch.setenv("BONNETJE_SYNC_HOUR", "6")
    assert effective(Settings(), {"sync_hour": 9}).sync_hour == 6


def test_effective_keeps_the_lock_set_of_the_base() -> None:
    base = Settings()
    effective(base, {"sync_hour": 9})
    assert locked_names(base) == frozenset()


def test_saved_local_off_is_ignored_without_oidc(monkeypatch: pytest.MonkeyPatch) -> None:
    assert effective(Settings(), {"auth_local": False}).auth_local is True
    monkeypatch.setenv("BONNETJE_OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("BONNETJE_OIDC_CLIENT_ID", "bonnetje")
    assert effective(Settings(), {"auth_local": False}).auth_local is False


async def test_values_are_cached_until_the_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    loads: list[int] = []

    async def fake_load() -> dict[str, bool | int]:
        loads.append(1)
        return {"sync_hour": len(loads)}

    monkeypatch.setattr(app_settings, "load_saved", fake_load)
    clock = FakeClock()
    saved = SavedSettings(clock=clock)

    assert await saved.values() == {"sync_hour": 1}
    clock.now += 59
    assert await saved.values() == {"sync_hour": 1}
    clock.now += 2
    assert await saved.values() == {"sync_hour": 2}
    saved.forget()
    assert await saved.values() == {"sync_hour": 3}


async def test_failed_read_keeps_the_last_values(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    results: list[dict[str, bool | int] | Exception] = [{"sync_hour": 9}, OSError("db down")]

    async def fake_load() -> dict[str, bool | int]:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(app_settings, "load_saved", fake_load)
    clock = FakeClock()
    saved = SavedSettings(clock=clock)
    assert await saved.values() == {"sync_hour": 9}
    clock.now += 61
    with caplog.at_level(logging.WARNING):
        assert await saved.values() == {"sync_hour": 9}
    assert "saved settings" in caplog.text

    async def broken() -> dict[str, bool | int]:
        raise OSError("db down")

    monkeypatch.setattr(app_settings, "load_saved", broken)
    assert await SavedSettings(clock=clock).values() == {}


async def test_read_saved_returns_only_set_columns(
    app_db: None, clear_app_settings: None, owner_url: str
) -> None:
    await owner_execute(
        owner_url, "update instance_setting set sync_hour = 9, catalogue_enabled = false"
    )
    assert await load_saved() == {"sync_hour": 9, "catalogue_enabled": False}


async def test_api_uses_saved_values(
    clear_app_settings: None, owner_url: str, api_client: httpx.AsyncClient
) -> None:
    await owner_execute(owner_url, "update instance_setting set catalogue_enabled = false")
    assert (await api_client.get("/api/catalogue")).json()["enabled"] is False


@pytest.fixture
def catalogue_on_in_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_CATALOGUE_ENABLED", "true")


async def test_api_env_value_wins(
    clear_app_settings: None,
    owner_url: str,
    catalogue_on_in_env: None,
    api_client: httpx.AsyncClient,
) -> None:
    await owner_execute(owner_url, "update instance_setting set catalogue_enabled = false")
    assert (await api_client.get("/api/catalogue")).json()["enabled"] is True


async def test_login_lasts_the_saved_days(
    clear_app_settings: None,
    owner_url: str,
    make_local_user: LocalUserFactory,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_sleep(seconds: float) -> None:
        pass

    monkeypatch.setattr(throttle, "sleep", no_sleep)
    await owner_execute(owner_url, "update instance_setting set session_days = 2")
    username = unique("brief")
    await make_local_user(username, PASSWORD)
    client = await make_client()

    response = await client.post(
        "/auth/local/login", json={"identifier": username, "password": PASSWORD}
    )

    assert response.status_code == 200
    assert "Max-Age=172800" in response.headers["set-cookie"]
    token = response.cookies[SESSION_COOKIE]
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        expires_at = await conn.fetchval(
            "select expires_at from web_session where token_hash = $1",
            hashlib.sha256(token.encode()).hexdigest(),
        )
    finally:
        await conn.close()
    assert abs(expires_at - (datetime.now(UTC) + timedelta(days=2))) < timedelta(minutes=1)
