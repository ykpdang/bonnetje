"""Sending a message through Apprise without letting a URL reach the logs or the inside network.

An Apprise URL holds the tokens of the service it posts to. Nothing here logs one, and the
text of an exception is never logged because it may repeat the URL; only its type is.

Every Apprise call runs in a thread of its own pool, in a fresh context in which
guard.sending_connections applies the address rule to each connection the call makes.
Apprise is set not to follow HTTP redirects, whatever the URL asks for.

Apprise reads several URLs out of one string when they are separated by white space or commas.
A target must load as exactly one service, and the scheme of that service, not the text the
user typed, must be on the allowlist.

Apprise sends through requests, which uses the proxy named by HTTPS_PROXY, HTTP_PROXY or
ALL_PROXY. The address check would then see the proxy and not the real destination, so a send
under the address rules is refused while such a variable is set.
"""

import asyncio
import contextvars
import logging
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import apprise

from bonnetje.notify.guard import (
    ALLOWED_SCHEMES,
    UrlRefused,
    install_connection_guard,
    sending_connections,
)

log = logging.getLogger("bonnetje.notify")

SEND_TIMEOUT_SECONDS = 20
SEND_THREADS = 4
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")

# Apprise logs what it sends to and why a send failed, URLs included.
logging.getLogger("apprise").setLevel(logging.CRITICAL)

install_connection_guard()
_executor = ThreadPoolExecutor(max_workers=SEND_THREADS, thread_name_prefix="bonnetje-notify")


def new_apprise() -> apprise.Apprise:
    """Make an Apprise instance that does not follow redirects. Tests replace this to avoid
    real network traffic.

    :return: An empty instance.
    """
    return apprise.Apprise(asset=apprise.AppriseAsset(http_redirects=False))


def url_kind(url: str) -> str:
    """Return the scheme of an Apprise URL, the only part safe to show.

    :param url: The URL.
    :return: The scheme in lower case, like ntfy or tgram; "unknown" without one.
    """
    scheme, separator, _ = url.partition("://")
    return scheme.strip().lower() if separator and scheme.strip() else "unknown"


async def _in_send_thread[T](function: Callable[[], T]) -> T:
    """Run a function in the send pool, in a fresh context."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, contextvars.Context().run, function)


def proxy_configured() -> bool:
    """Say whether the environment names a proxy that Apprise would send through.

    :return: True when HTTPS_PROXY, HTTP_PROXY or ALL_PROXY is set to something, in either case.
    """
    return any(os.environ.get(name) or os.environ.get(name.lower()) for name in PROXY_VARIABLES)


def _single_scheme(notifier: apprise.Apprise) -> str:
    """Return the scheme of the one service a URL loaded as.

    :param notifier: An instance the URL was added to.
    :return: The scheme the service was loaded with, in lower case.
    :raises UrlRefused: invalid_url when Apprise loaded nothing, one_url_per_target when it
        loaded more than one service, scheme_not_allowed when the service is not on the
        allowlist.
    """
    services = list(notifier)
    if not services:
        raise UrlRefused("invalid_url", "Apprise does not understand this URL")
    if len(services) > 1:
        raise UrlRefused(
            "one_url_per_target", "A target holds one URL; add each URL as its own target"
        )
    scheme = str(getattr(services[0], "schema", "") or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UrlRefused("scheme_not_allowed", "This kind of URL is not supported")
    return scheme


def _inspect(url: str) -> str:
    notifier = new_apprise()
    try:
        with sending_connections(allow_private=False):
            added = notifier.add(url)
    except Exception:
        added = False
    if not added:
        raise UrlRefused("invalid_url", "Apprise does not understand this URL")
    return _single_scheme(notifier)


async def load_target(url: str) -> str:
    """Load a URL in Apprise and check what it became.

    :param url: The URL a user typed.
    :return: The scheme of the one service it loaded as, the kind to store.
    :raises UrlRefused: invalid_url when Apprise does not understand it, one_url_per_target
        when it holds several URLs, scheme_not_allowed when the loaded service is not on the
        allowlist.
    """
    return await _in_send_thread(lambda: _inspect(url))


async def is_valid_url(url: str) -> bool:
    """Say whether a URL loads as exactly one allowed service.

    :param url: The URL.
    :return: True when load_target accepts it.
    """
    try:
        await load_target(url)
    except UrlRefused:
        return False
    return True


def _no_redirects(notifier: apprise.Apprise) -> None:
    """Turn off redirects on every loaded service, also one whose URL says redirect=yes."""
    for service in notifier:
        if hasattr(service, "redirects"):
            service.redirects = False


def _send(url: str, title: str, body: str, allow_private: bool) -> bool:
    reason = "not accepted"
    if not allow_private and proxy_configured():
        log.warning("a %s notification was refused (proxy_configured)", url_kind(url))
        return False
    with sending_connections(allow_private) as policy:
        try:
            notifier = new_apprise()
            if not notifier.add(url):
                reason = "not a valid URL"
            else:
                _single_scheme(notifier)
                _no_redirects(notifier)
                if notifier.notify(
                    body=body,
                    title=title,
                    body_format=apprise.NotifyFormat.TEXT,
                    timeout=SEND_TIMEOUT_SECONDS,
                ):
                    return True
        except UrlRefused as refused:
            reason = refused.code
        except Exception as exc:
            reason = type(exc).__name__
        if policy.refused:
            reason = "private_address"
    log.warning("a %s notification was not delivered (%s)", url_kind(url), reason)
    return False


async def send(url: str, title: str, body: str, allow_private: bool) -> bool:
    """Send a plain text message to one Apprise URL, off the event loop.

    :param url: The Apprise URL.
    :param title: The message title.
    :param body: The message text.
    :param allow_private: Whether the send may connect to private and internal addresses.
    :return: True when the service accepted the message. Nothing is sent when the URL does not
        load as exactly one allowed service, or when a proxy variable is set and allow_private
        is off. A failure is logged with the kind of the URL and a short reason
        (private_address when a connection was refused), never the URL.
    """
    return await _in_send_thread(lambda: _send(url, title, body, allow_private))
