"""Which notification URLs are allowed: schemes and private addresses."""

from collections.abc import AsyncIterator
from datetime import datetime

import asyncpg
import httpx
import pytest
from fake_apprise import FakeApprise
from test_api_data import _user_id
from test_notify import MONDAY_MORNING, subscriber

from bonnetje.config import get_settings
from bonnetje.db.engine import user_session
from bonnetje.notify import guard
from bonnetje.notify.service import Notifier

HOSTS: dict[str, list[str]] = {
    "ntfy.example.com": ["93.184.216.34"],
    "internal.example.com": ["10.1.2.3"],
    "mixed.example.com": ["93.184.216.34", "192.168.0.9"],
    "gone.example.com": [],
    "localhost": ["127.0.0.1", "::1"],
}


@pytest.fixture(autouse=True)
def _resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(host: str) -> list[str]:
        return HOSTS.get(host, [])

    monkeypatch.setattr(guard, "resolve", fake_resolve)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "100.127.255.254",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fd12:3456::1",
        "fec0::1",
        "feff::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:5",
        "64:ff9b::7f00:1",
        "2002:a9fe:a9fe::1",
        "2001:0:4136:e378:8000:63bf:f5ff:fffe",
        "::a00:5",
        "not an address",
    ],
)
def test_non_public_addresses(address: str) -> None:
    assert not guard.is_public(address)


@pytest.mark.parametrize(
    "address",
    ["93.184.216.34", "8.8.8.8", "100.128.0.1", "2606:2800:220:1::1", "64:ff9b::5db8:d822"],
)
def test_public_addresses(address: str) -> None:
    assert guard.is_public(address)


@pytest.mark.parametrize(
    "url",
    [
        "ntfy://127.0.0.1/topic",
        "ntfy://localhost:8080/topic",
        "ntfys://user:pw@10.0.0.2/topic",
        "gotify://169.254.169.254/token",
        "json://100.64.0.1/hook",
        "form://[::1]/hook",
        "json://internal.example.com/hook",
        "ntfy://mixed.example.com/topic",
        "mailto://u:p@internal.example.com",
        "mailto://u:p@ntfy.example.com?smtp=192.168.1.5",
    ],
)
async def test_private_hosts_are_refused(url: str) -> None:
    with pytest.raises(guard.UrlRefused) as refused:
        await guard.check_url(url, allow_private=False)
    assert refused.value.code == "private_address"
    assert url not in refused.value.message


async def test_an_unresolvable_host_is_refused() -> None:
    with pytest.raises(guard.UrlRefused) as refused:
        await guard.check_url("gotify://gone.example.com/token", allow_private=False)
    assert refused.value.code == "unresolvable_host"


@pytest.mark.parametrize(
    "url",
    [
        "ntfy://my-topic",
        "ntfy://ntfy.example.com/topic",
        "ntfys://user:pw@ntfy.example.com/topic",
        "tgram://123:token/456",
        "discord://id/token",
        "mailto://user:pw@ntfy.example.com",
        "json://ntfy.example.com/hook",
        "form://93.184.216.34/hook",
    ],
)
async def test_public_destinations_are_allowed(url: str) -> None:
    await guard.check_url(url, allow_private=False)


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "xml://localhost/x", "dbus://", "gnome://", "windows://", "x"]
)
async def test_local_and_unknown_schemes_are_refused_even_when_private_is_allowed(url: str) -> None:
    with pytest.raises(guard.UrlRefused) as refused:
        await guard.check_url(url, allow_private=True)
    assert refused.value.code == "scheme_not_allowed"


async def test_allowing_private_lifts_the_address_rule() -> None:
    await guard.check_url("ntfy://127.0.0.1/topic", allow_private=True)
    await guard.check_url("json://internal.example.com/hook", allow_private=True)


async def _add(client: httpx.AsyncClient, url: str) -> httpx.Response:
    return await client.post("/api/notifications/targets", json={"url": url})


async def test_the_api_refuses_private_hosts_and_bad_schemes(
    api_client: httpx.AsyncClient, fake_apprise: type[FakeApprise]
) -> None:
    private = await _add(api_client, "ntfy://internal.example.com/secret-topic")
    assert private.status_code == 422 and private.json()["detail"] == "private_address"
    literal = await _add(api_client, "ntfy://10.0.0.1/secret-topic")
    assert literal.json()["detail"] == "private_address"
    scheme = await _add(api_client, "file:///etc/passwd")
    assert scheme.json()["detail"] == "scheme_not_allowed"
    assert "secret-topic" not in private.text + literal.text
    assert (await _add(api_client, "ntfy://ntfy.example.com/secret-topic")).status_code == 201
    assert (await api_client.get("/api/notifications")).json()["targets"][0]["kind"] == "ntfy"


async def test_the_instance_setting_allows_private_hosts(
    api_client: httpx.AsyncClient,
    fake_apprise: type[FakeApprise],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await _add(api_client, "ntfy://10.0.0.1/topic")).status_code == 422
    monkeypatch.setattr(get_settings(), "notifications_allow_private", True)
    app = api_client._transport.app  # type: ignore[attr-defined]
    monkeypatch.setattr(app.state.settings, "notifications_allow_private", True)
    assert (await _add(api_client, "ntfy://10.0.0.1/topic")).status_code == 201


async def test_an_admin_may_use_private_hosts(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, fake_apprise: type[FakeApprise]
) -> None:
    me = await _user_id(api_client)
    assert (await _add(api_client, "ntfy://10.0.0.1/topic")).status_code == 422
    await owner.execute("update app_user set is_admin = true where id = $1", me)
    assert (await _add(api_client, "ntfy://10.0.0.1/topic")).status_code == 201
    # The scheme list still applies to admins.
    assert (await _add(api_client, "file:///etc/passwd")).status_code == 422


async def test_a_disabled_admin_is_not_exempt(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, fake_apprise: type[FakeApprise]
) -> None:
    me = await _user_id(api_client)
    await owner.execute(
        "update app_user set is_admin = true, disabled_at = now() where id = $1", me
    )
    async with user_session(me) as session:
        assert await guard.is_admin(session, me) is False


async def test_the_address_is_checked_again_when_sending(
    app_db: None,
    make_user: object,
    owner: asyncpg.Connection,
    fake_apprise: type[FakeApprise],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await owner.execute("delete from notification_target")
    await owner.execute("delete from notification_setting")
    user = await subscriber(make_user, owner, "ntfy://ntfy.example.com/topic")  # type: ignore[arg-type]
    await owner.execute(
        "update notification_setting set weekly_enabled = false, monthly_enabled = false"
        " where user_id = $1",
        user,
    )
    await owner.execute(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, status)"
        " values ($1, 'a', 'r', 'needs_relink')",
        user,
    )
    moved: dict[str, list[str]] = {**HOSTS, "ntfy.example.com": ["10.9.9.9"]}

    async def rebound(host: str) -> list[str]:
        return moved.get(host, [])

    monkeypatch.setattr(guard, "resolve", rebound)
    notifier = Notifier(get_settings())
    now: datetime = MONDAY_MORNING
    await notifier.run_pass(now)
    assert fake_apprise.attempts == []

    monkeypatch.setattr(get_settings(), "notifications_allow_private", True)
    await Notifier(get_settings()).run_pass(now)
    assert len(fake_apprise.sent) == 1
