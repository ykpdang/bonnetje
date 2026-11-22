"""Keeps the tests off the network.

Importing this module (conftest does so before the app is imported) makes every outgoing
connection to a host outside this machine and its private networks fail: resolving a public
host name, and connecting to a public IP address. The database container is reached on the
loopback or a private address, so it keeps working.

A test that needs a response must fake the client (respx, the fake AH client, the fake
Apprise). Each block is also recorded, so the test fails even when the code under test
swallows the error.
"""

import ipaddress
import socket
from typing import Any

BLOCKED: list[str] = []

_MESSAGE = (
    "Tests must not use the network, but this test tried to reach {target}. "
    "Fake the client instead (respx, FakeAhClient, fake_apprise or monkeypatch)."
)


class NetworkBlockedError(OSError):
    """A test tried to reach a host outside this machine and its private networks."""


def _is_local_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified


def _block(target: str) -> NetworkBlockedError:
    BLOCKED.append(target)
    return NetworkBlockedError(_MESSAGE.format(target=target))


_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    name = host.decode() if isinstance(host, bytes) else host
    if isinstance(name, str) and name and name != "localhost" and not _is_local_address(name):
        try:
            ipaddress.ip_address(name)
        except ValueError:
            if not name.endswith((".localhost", ".local", ".internal")):
                raise _block(name) from None
    return _real_getaddrinfo(host, *args, **kwargs)


def _check(sock: socket.socket, address: Any) -> None:
    if (
        sock.family in (socket.AF_INET, socket.AF_INET6)
        and isinstance(address, tuple)
        and address
        and isinstance(address[0], str)
        and not _is_local_address(address[0])
        and address[0] != "localhost"
    ):
        raise _block(f"{address[0]}:{address[1] if len(address) > 1 else ''}")


def _connect(self: socket.socket, address: Any) -> None:
    _check(self, address)
    return _real_connect(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    _check(self, address)
    return _real_connect_ex(self, address)


def install() -> None:
    """Replace the resolver and the connect calls of socket. Calling this again does nothing."""
    if socket.getaddrinfo is _getaddrinfo:
        return
    socket.getaddrinfo = _getaddrinfo
    socket.socket.connect = _connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign]


install()
