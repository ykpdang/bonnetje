"""The connection guard of notification sends, with the real Apprise library.

No traffic leaves the machine: host names resolve from a fixed table and every connection a
send is allowed to make is recorded and then refused, below the guard, at the socket layer.
"""

import asyncio
import logging
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import pytest
from apprise.utils import wkd
from sqlalchemy.engine import make_url

from bonnetje.notify import guard, sender

HOSTS = {
    "example.com": "93.184.216.34",
    "hooks.example.com": "93.184.216.35",
    "internal.example": "10.1.2.3",
    "org.10.0.0.1.nip.io": "10.0.0.1",
}
TEST_ADDRESSES = {*HOSTS.values(), "127.0.0.1", "10.0.0.5", "192.168.1.5"}
SEND_PORTS = {25, 80, 443, 465, 587, 8080}
ZULIP_TOKEN = "a" * 32


@dataclass
class Network:
    """What the sends tried. made are the connections the guard let through."""

    made: list[tuple[str, int]] = field(default_factory=list)
    leaked: list[tuple[str, int]] = field(default_factory=list)
    hold: threading.Event | None = None
    entered: threading.Event = field(default_factory=threading.Event)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[Network]:
    """Resolve the test hosts from HOSTS and stop every send connection at the socket."""
    net = Network()
    real_getaddrinfo = socket.getaddrinfo
    real_connect = guard._os_connect

    def fake_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(host, bytes):
            host = host.decode()
        if host in HOSTS:
            host = HOSTS[host]
        elif str(host) != "localhost" and not guard._is_literal(str(host)):
            raise socket.gaierror(socket.EAI_NONAME, "unknown test host")
        return real_getaddrinfo(host, port, *args, **kwargs)

    def fake_connect(sock: socket.socket, address: Any) -> None:
        host, port = address[0], address[1]
        if guard._policy.get() is None:
            # The database also runs on 127.0.0.1, on a port of its own.
            if host not in TEST_ADDRESSES or port not in SEND_PORTS:
                return real_connect(sock, address)
            net.leaked.append((host, port))
        else:
            net.made.append((host, port))
            net.entered.set()
            if net.hold is not None:
                net.hold.wait(10)
        raise ConnectionRefusedError("stopped by the test network")

    def fake_connect_ex(sock: socket.socket, address: Any) -> int:
        try:
            fake_connect(sock, address)
        except ConnectionRefusedError:
            return 111
        return 0

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(guard, "_os_connect", fake_connect)
    monkeypatch.setattr(guard, "_os_connect_ex", fake_connect_ex)
    yield net
    assert net.leaked == []


@pytest.mark.parametrize(
    "url",
    [
        "json://a@127.0.0.1@example.com/x",
        "json://a:b@10.0.0.5:8080@example.com/",
        "ntfy://10.0.0.5?to=topic",
        "ntfy://10.0.0.5?mode=private&to=topic",
        f"lametric://{'a' * 64}@192.168.1.5",
        f"zulip://bot@org.10.0.0.1.nip.io/{ZULIP_TOKEN}",
        "json://internal.example/hook",
        "form://[::ffff:127.0.0.1]/hook",
    ],
)
async def test_private_addresses_are_refused_when_connecting(
    url: str, network: Network, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="bonnetje.notify")
    assert not await sender.send(url, "title", "body", allow_private=False)
    assert all(guard.is_public(host) for host, _ in network.made), network.made
    assert "private_address" in caplog.text


async def test_a_mail_key_lookup_cannot_reach_a_private_address(network: Network) -> None:
    """The WKD lookup of mailto?wkd=yes. Without PGP support Apprise stops before the lookup,
    so the lookup is also run directly, with Apprise's own address filter switched off."""
    url = "mailto://user:pass@example.com?to=bob@internal.example&wkd=yes"
    assert not await sender.send(url, "title", "body", allow_private=False)
    assert all(guard.is_public(host) for host, _ in network.made), network.made

    def lookup() -> tuple[object, int]:
        with guard.sending_connections(allow_private=False) as policy:
            return wkd.AppriseWKDController().fetch("bob@internal.example"), policy.refused

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wkd, "is_public_ip_address", lambda *_: True)
        found, refused = await asyncio.to_thread(lookup)
    assert found is None and refused > 0
    assert all(guard.is_public(host) for host, _ in network.made), network.made


async def test_a_public_destination_is_allowed(network: Network) -> None:
    assert not await sender.send("json://hooks.example.com/hook", "t", "b", allow_private=False)
    assert ("93.184.216.35", 80) in network.made


async def test_private_addresses_are_allowed_when_private_is_allowed(network: Network) -> None:
    await sender.send("json://a@127.0.0.1@example.com/x", "t", "b", allow_private=True)
    assert ("127.0.0.1", 80) in network.made


def test_redirects_are_off_whatever_the_url_says() -> None:
    notifier = sender.new_apprise()
    assert notifier.add("json://hooks.example.com/hook?redirect=yes")
    sender._no_redirects(notifier)
    assert [service.redirects for service in notifier] == [False]
    fresh = sender.new_apprise()
    assert fresh.add("json://hooks.example.com/hook")
    assert [service.redirects for service in fresh] == [False]


def test_the_guard_does_nothing_outside_a_send() -> None:
    sock = socket.socket()
    try:
        guard._check_connection(sock, ("127.0.0.1", 80))
        with guard.sending_connections(allow_private=False):
            with pytest.raises(guard.AddressRefused):
                guard._check_connection(sock, ("127.0.0.1", 80))
            with pytest.raises(guard.AddressRefused):
                guard._check_connection(sock, ("example.com", 80))
            guard._check_connection(sock, ("93.184.216.34", 80))
        guard._check_connection(sock, ("127.0.0.1", 80))
    finally:
        sock.close()


def test_connect_ex_to_a_private_address_is_refused_in_a_send() -> None:
    guard.install_connection_guard()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    address = listener.getsockname()
    sock = socket.socket()
    try:
        with guard.sending_connections(allow_private=False) as policy:
            with pytest.raises(guard.AddressRefused):
                sock.connect_ex(("10.0.0.1", 80))
            with pytest.raises(guard.AddressRefused):
                sock.connect_ex(address)
            assert policy.refused == 2
        with guard.sending_connections(allow_private=True) as policy:
            assert sock.connect_ex(address) == 0
            assert policy.refused == 0
    finally:
        sock.close()
        listener.close()


def test_connect_ex_reaches_the_socket_outside_a_send() -> None:
    guard.install_connection_guard()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    sock = socket.socket()
    try:
        assert sock.connect_ex(listener.getsockname()) == 0
    finally:
        sock.close()
        listener.close()


def test_udp_sendto_to_a_private_address_is_refused_in_a_send() -> None:
    guard.install_connection_guard()
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(5)
    sender_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with guard.sending_connections(allow_private=False) as policy:
            with pytest.raises(guard.AddressRefused):
                sender_sock.sendto(b"x", ("127.0.0.1", 514))
            with pytest.raises(guard.AddressRefused):
                sender_sock.sendto(b"x", 0, receiver.getsockname())
            assert policy.refused == 2
        with guard.sending_connections(allow_private=True):
            sender_sock.sendto(b"allowed", receiver.getsockname())
        assert receiver.recv(16) == b"allowed"
        sender_sock.sendto(b"outside", receiver.getsockname())
        assert receiver.recv(16) == b"outside"
    finally:
        sender_sock.close()
        receiver.close()


async def test_a_host_that_does_not_resolve_has_no_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise socket.gaierror(socket.EAI_NONAME, "unknown host")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert await guard.resolve("nowhere.example") == []


@pytest.mark.skipif(not hasattr(socket.socket, "sendmsg"), reason="no sendmsg on this platform")
def test_sendmsg_to_a_private_address_is_refused_in_a_send() -> None:
    guard.install_connection_guard()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sendmsg: Any = getattr(sock, "sendmsg")  # noqa: B009
    try:
        with guard.sending_connections(allow_private=False) as policy:
            with pytest.raises(guard.AddressRefused):
                sendmsg([b"x"], [], 0, ("127.0.0.1", 9))
            with pytest.raises(guard.AddressRefused):
                sendmsg([b"x"], [], 0, address=("10.0.0.5", 9))
            assert policy.refused == 2
    finally:
        sock.close()


async def test_the_database_still_connects_while_a_send_is_held(
    network: Network, owner_url: str
) -> None:
    network.hold = threading.Event()
    sending = asyncio.create_task(
        sender.send("json://hooks.example.com/hook", "t", "b", allow_private=False)
    )
    try:
        assert await asyncio.to_thread(network.entered.wait, 10)
        url = make_url(owner_url)
        conn = await asyncpg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            database=url.database,
        )
        try:
            assert await conn.fetchval("select 1") == 1
        finally:
            await conn.close()
        assert not sending.done()
    finally:
        network.hold.set()
    assert await sending is False
    assert network.made == [("93.184.216.35", 80)]
