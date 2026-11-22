"""Which Apprise URLs a user may send to, and which addresses a send may connect to.

Sending is done by the server, so a URL could otherwise make it post to a service inside the
network it runs in. Three rules keep that from happening to a normal user:

- Only schemes of common push, chat and mail services are accepted. json, jsons, form and
  forms, which post to any address, are accepted too, but only under the address rules.
- When a URL is saved, and again before each send, a URL that names a server (a self-hosted
  ntfy or Gotify, an SMTP host, a json target, and so on) must name one with a public
  address. This check reads the URL with its own parser, which does not always agree with
  Apprise's, so it only turns most mistakes away early with a clear error.
- Every connection a send makes is checked when it is made (see sending_connections). The
  connection is refused unless the address it goes to is public. This covers whatever host
  Apprise picks from the URL, HTTP redirects and a host whose address changes after the
  early check. Only connections made through Python's socket.socket are seen.

A public address is one that is not loopback, link-local (which includes the cloud metadata
address), private (RFC 1918 and fc00::/7), site-local (fec0::/10), carrier-grade NAT
(100.64.0.0/10), reserved, multicast or unspecified, and not an IPv6 address that wraps such
an IPv4 address (IPv4-mapped, IPv4-compatible, NAT64, 6to4 or Teredo).

The address rules are lifted for an instance admin and for everyone when the instance sets
BONNETJE_NOTIFICATIONS_ALLOW_PRIVATE.
"""

import asyncio
import contextlib
import errno
import ipaddress
import socket
from collections.abc import Generator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.config import Settings
from bonnetje.db.models import AppUser

PUBLIC_SERVICE_SCHEMES = frozenset(
    {
        "ntfy",
        "ntfys",
        "tgram",
        "discord",
        "slack",
        "pover",
        "pushover",
        "pbul",
        "gotify",
        "gotifys",
        "mailto",
        "mailtos",
        "matrix",
        "matrixs",
        "mmost",
        "mmosts",
        "rocket",
        "rockets",
        "msteams",
        "signal",
        "signals",
        "zulip",
        "ifttt",
        "join",
        "line",
        "lametric",
        "prowl",
        "pushed",
        "pushsafer",
        "simplepush",
        "spush",
        "twist",
        "bark",
        "barks",
        "gchat",
        "wecombot",
        "feishu",
        "dingtalk",
        "sinch",
        "twilio",
        "sns",
        "apprise",
        "apprises",
    }
)
ANY_ADDRESS_SCHEMES = frozenset({"json", "jsons", "form", "forms"})
ALLOWED_SCHEMES = PUBLIC_SERVICE_SCHEMES | ANY_ADDRESS_SCHEMES

# Schemes whose URL names a server to connect to. The rest post to the service's own
# fixed address, so their host part is a token or an id.
SERVER_SCHEMES = frozenset(
    {
        "gotify",
        "gotifys",
        "mailto",
        "mailtos",
        "matrix",
        "matrixs",
        "mmost",
        "mmosts",
        "rocket",
        "rockets",
        "signal",
        "signals",
        "bark",
        "barks",
        "apprise",
        "apprises",
        "ntfy",
        "ntfys",
        *ANY_ADDRESS_SCHEMES,
    }
)

CGNAT = ipaddress.ip_network("100.64.0.0/10")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


class UrlRefused(Exception):
    """A URL that may not be used. code is the machine code the API answers with.

    The message never contains the URL.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def resolve(host: str) -> list[str]:
    """Resolve a host name to its addresses. Tests replace this to avoid real lookups.

    :param host: A host name or an IP address.
    :return: The addresses as text; empty when the host does not resolve.
    """
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in found})


def is_public(address: str) -> bool:
    """Say whether an address is one a normal user may send to.

    :param address: An IPv4 or IPv6 address.
    :return: False for loopback, link-local, private, site-local, carrier-grade NAT, reserved,
        multicast and unspecified addresses, and for IPv6 forms that wrap such an IPv4 address.
    """
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        ip = _embedded_ipv4(ip) or ip
    if isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local:
        return False
    return not (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_private
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or ip in CGNAT
    )


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """Return the IPv4 address an IPv6 address carries traffic to, if it wraps one.

    :param ip: An IPv6 address.
    :return: The IPv4 address of an IPv4-mapped, 6to4, Teredo (the client), NAT64
        (64:ff9b::/96) or IPv4-compatible address; None for any other address and for :: and
        ::1.
    """
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if ip in NAT64 or (ip in IPV4_COMPATIBLE and int(ip) > 1):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


class AddressRefused(ConnectionRefusedError):
    """A connection from a notification send to an address it may not reach."""


@dataclass
class _SendPolicy:
    """The address rule for the connections of one send.

    refused counts the connections that were refused, so the sender can say why a send
    failed.
    """

    allow_private: bool
    refused: int = 0


# Set only while a notification is being sent, in the context that runs the send. Apprise
# hands its work to its own threads with a copy of that context, so the rule follows it there;
# code that runs in any other context (the database, the AH client) never sees it.
_policy: ContextVar[_SendPolicy | None] = ContextVar("bonnetje_notify_policy", default=None)

_os_connect = socket.socket.connect
_os_connect_ex = socket.socket.connect_ex
_os_sendto = socket.socket.sendto
_os_sendmsg = getattr(socket.socket, "sendmsg", None)


def _check_connection(sock: socket.socket, address: Any) -> None:
    """Refuse a connection of a notification send to a non-public address.

    Outside a send this does nothing. Within one, an IPv4 or IPv6 address must be a public
    IP address; a host name is refused too, because the system would resolve it again on its
    own. Other socket families are refused.

    :param sock: The socket being connected.
    :param address: The address it is connected to.
    :raises AddressRefused: When the address is not allowed.
    """
    policy = _policy.get()
    if policy is None or policy.allow_private:
        return
    if (
        sock.family in (socket.AF_INET, socket.AF_INET6)
        and isinstance(address, tuple)
        and address
        and isinstance(address[0], str)
        and _is_literal(address[0])
        and is_public(address[0])
    ):
        return
    policy.refused += 1
    raise AddressRefused(errno.ECONNREFUSED, "a notification may not connect to this address")


def _guarded_connect(self: socket.socket, address: Any) -> None:
    _check_connection(self, address)
    return _os_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> int:
    _check_connection(self, address)
    return _os_connect_ex(self, address)


def _guarded_sendto(self: socket.socket, data: Any, *args: Any) -> int:
    if args:
        _check_connection(self, args[-1])
    return _os_sendto(self, data, *args)


def _guarded_sendmsg(self: socket.socket, buffers: Any, *args: Any, **kwargs: Any) -> int:
    assert _os_sendmsg is not None
    address = args[2] if len(args) > 2 else kwargs.get("address")
    if address is not None:
        _check_connection(self, address)
    return _os_sendmsg(self, buffers, *args, **kwargs)


def install_connection_guard() -> None:
    """Route socket connections through the address check of notification sends.

    This replaces connect, connect_ex, sendto and sendmsg on socket.socket, which every socket
    in the process uses, TLS sockets included. Outside a send the replacements only call the
    originals. Calling this again does nothing.
    """
    if socket.socket.connect is _guarded_connect:
        return
    socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
    socket.socket.sendto = _guarded_sendto  # type: ignore[method-assign, assignment]
    if _os_sendmsg is not None:
        socket.socket.sendmsg = _guarded_sendmsg  # type: ignore[method-assign, assignment]


@contextlib.contextmanager
def sending_connections(allow_private: bool) -> Generator[_SendPolicy]:
    """Apply the address rule to every connection made in this context until it ends.

    Run the send in a context of its own (a worker thread with a fresh context), so that
    nothing else in the process falls under the rule.

    :param allow_private: Whether private and internal addresses are allowed.
    :return: The policy in force, whose refused count tells how many connections were refused.
    """
    install_connection_guard()
    policy = _SendPolicy(allow_private)
    token = _policy.set(policy)
    try:
        yield policy
    finally:
        _policy.reset(token)


def _scheme(url: str) -> str:
    scheme, separator, _ = url.partition("://")
    return scheme.strip().lower() if separator else ""


def _hosts(url: str, scheme: str) -> list[str]:
    """Return the host names a URL makes the server connect to, if it names any."""
    if scheme not in SERVER_SCHEMES:
        return []
    parts = urlsplit(url)
    hosts: list[str] = []
    named_server = True
    if scheme in ("ntfy", "ntfys"):
        # ntfy://topic uses the public ntfy.sh; a server needs a path or credentials.
        named_server = bool(parts.path.strip("/")) or "@" in parts.netloc
    if named_server and parts.hostname:
        hosts.append(parts.hostname)
    if scheme in ("mailto", "mailtos"):
        hosts += parse_qs(parts.query).get("smtp", [])
    return hosts


async def check_url(url: str, allow_private: bool) -> None:
    """Refuse a URL a user may not send to.

    :param url: The Apprise URL.
    :param allow_private: Whether private and internal addresses are allowed, for an admin or
        when the instance allows them.
    :raises UrlRefused: scheme_not_allowed for a scheme outside the allowlist;
        private_address for a host that is, or resolves to, a non-public address;
        unresolvable_host for a host that does not resolve. Without allow_private a
        json or form URL is held to the same address rule as the server schemes.
    """
    scheme = _scheme(url)
    if scheme not in ALLOWED_SCHEMES:
        raise UrlRefused("scheme_not_allowed", "This kind of URL is not supported")
    if allow_private:
        return
    hosts = _hosts(url, scheme)
    if scheme in ANY_ADDRESS_SCHEMES and not hosts:
        raise UrlRefused("private_address", "This URL has no host to check")
    for host in hosts:
        addresses = [host] if _is_literal(host) else await resolve(host)
        if not addresses:
            raise UrlRefused("unresolvable_host", "The host of this URL does not resolve")
        if not all(is_public(address) for address in addresses):
            raise UrlRefused(
                "private_address",
                "This URL points to a private or internal address, which is not allowed",
            )


def _is_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


async def is_admin(session: AsyncSession, user_id: UUID) -> bool:
    """Say whether a user is an enabled instance admin.

    :param session: A session for that user.
    :param user_id: The user.
    :return: True when app_user.is_admin is set and the account is not disabled.
    """
    user = await session.get(AppUser, user_id)
    return user is not None and user.is_admin and user.disabled_at is None


async def private_allowed(session: AsyncSession, user_id: UUID, settings: Settings) -> bool:
    """Say whether a user may use private and internal addresses.

    :param session: A session for that user.
    :param user_id: The user.
    :param settings: The app settings.
    :return: True when the instance allows it for everyone or the user is an admin.
    """
    return settings.notifications_allow_private or await is_admin(session, user_id)
