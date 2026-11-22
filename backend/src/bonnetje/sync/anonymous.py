"""The instance's anonymous AH session, which the catalogue crawl uses instead of a login.

The crawl sends hundreds of requests, so it never uses the session of a linked user. AH hands
out anonymous tokens to anyone, and they read the product catalogue just like a member's
tokens do. The instance keeps one anonymous session in ah_anonymous_session: its tokens
(encrypted like those of linked accounts), and the device profile and installation id it
presents itself with, which stay the same for as long as the row lives.

The session is created on first use. Its access token is renewed with the refresh token when
it expires within RENEW_MARGIN or its expiry is unknown, and once more during a client's
lifetime when AH rejects it. When AH no longer accepts the refresh token, a new anonymous
session is requested, keeping the device profile. When AH cannot be reached or refuses for
another reason, the stored session is left as it is and the renewal fails with
SessionFailed.

AH rotates the refresh token on every renewal, so renewals must not run at the same time:
the caller holds the crawl's lock (see bonnetje.sync.catalogue) while it uses the client.
Nothing here reads or writes a user's account.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from bonnetje.ah.client import AHAuthError, AHClient, AHError, TokenSet
from bonnetje.ah.device import DeviceProfile, pick_device_profile, to_platform
from bonnetje.config import Settings
from bonnetje.crypto import decrypt, encrypt
from bonnetje.db.engine import system_session
from bonnetje.db.models import AhAnonymousSession

log = logging.getLogger("bonnetje.sync.anonymous")

RENEW_MARGIN = timedelta(days=1)


class SessionFailed(AHError):
    """The anonymous session could not be created or renewed.

    The stored session is kept; the next run tries again. The message says what AH did.
    """


async def anonymous_client(
    settings: Settings, *, http: httpx.AsyncClient | None = None, now: datetime | None = None
) -> AHClient:
    """Return an AH client with the anonymous access token, renewed first when needed.

    The session is created when there is none. Tokens AH returns are committed at once.
    Call it while holding the crawl's lock and keep holding it while using the client. The
    caller closes the client.

    :param settings: The app settings.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :return: The client; AH rejecting its access token during its lifetime renews it once.
    :raises SessionFailed: If the session could not be created or renewed.
    """
    now = now or datetime.now(UTC)
    async with system_session() as session:
        row = await session.get(AhAnonymousSession, True)
        if row is None:
            client = AHClient(settings, http=http, device=pick_device_profile("ios"))
            created = True
            expires_at = None
        else:
            device = DeviceProfile(
                row.device_model, row.device_os, to_platform(row.platform), row.installation_id
            )
            client = AHClient(
                settings, access_token=decrypt(row.access_token_enc), http=http, device=device
            )
            created = False
            expires_at = row.access_expires_at

    async def after_rejection() -> None:
        await renew(client)

    client.reauthorize = after_rejection
    try:
        if created:
            await _request_session(client)
        elif expires_at is None or expires_at - now < RENEW_MARGIN:
            await renew(client)
    except BaseException:
        await client.aclose()
        raise
    return client


async def renew(client: AHClient) -> None:
    """Give the client a new anonymous access token.

    The stored tokens are read again first: when their access token is no longer the
    client's, someone renewed the session meanwhile and the client takes the stored one.
    Otherwise the stored refresh token is sent, or when AH rejects it a new anonymous session
    is requested.

    :param client: The client to renew; its access token is replaced.
    :raises SessionFailed: If AH cannot be reached or refuses.
    """
    async with system_session() as session:
        row = await session.get(AhAnonymousSession, True)
        stored = None if row is None else (decrypt(row.access_token_enc), row.refresh_token_enc)
    if stored is None:
        await _request_session(client)
        return
    access_token, refresh_token_enc = stored
    if access_token != client.access_token:
        client.access_token = access_token
        return
    try:
        tokens = await client.refresh(decrypt(refresh_token_enc))
    except AHAuthError:
        log.info("AH no longer accepts the anonymous refresh token; requesting a new session")
        await _request_session(client)
        return
    except AHError as error:
        raise _failed(error) from error
    await _store(client.device, tokens)
    client.access_token = tokens.access_token
    log.info("renewed the anonymous AH session")


async def _request_session(client: AHClient) -> None:
    """Request a new anonymous session for the client's device and store it."""
    try:
        tokens = await client.anonymous_token()
    except AHError as error:
        raise _failed(error) from error
    await _store(client.device, tokens)
    client.access_token = tokens.access_token
    log.info("started an anonymous AH session")


def _failed(error: AHError) -> SessionFailed:
    said = error.detail or error.code
    status = f"HTTP {error.status}" if error.status else "no answer"
    return SessionFailed(
        f"Could not get the anonymous AH session ({status}{f': {said}' if said else ''})."
    )


async def _store(device: DeviceProfile, tokens: TokenSet) -> None:
    """Write the session, keeping its creation time and, once set, its device profile."""
    values = {
        "access_token_enc": encrypt(tokens.access_token),
        "refresh_token_enc": encrypt(tokens.refresh_token),
        "access_expires_at": tokens.expires_at,
        "renewed_at": datetime.now(UTC),
    }
    profile = {
        "platform": device.platform,
        "device_model": device.model,
        "device_os": device.os_version,
        "installation_id": device.installation_id or str(uuid.uuid4()),
    }
    async with system_session() as session:
        statement = insert(AhAnonymousSession).values(id=True, **values, **profile)
        await session.execute(
            statement.on_conflict_do_update(index_elements=[AhAnonymousSession.id], set_=values)
        )


async def forget_access_token() -> None:
    """Make the next client renew the access token before its first request."""
    async with system_session() as session:
        await session.execute(update(AhAnonymousSession).values(access_expires_at=None))
