"""A user's stored AH tokens: linking, handing out a client, and refreshing.

AH rotates the refresh token on every refresh, and a used refresh token stops working. Every
refresh therefore runs while the user's account lock is held (see bonnetje.sync.lock), and
reads the stored tokens again inside that lock just before it sends them, so two processes
never send the same refresh token. The rotated tokens are written only while the stored
refresh token is still the one that was sent: when the account was linked again meanwhile,
the new link wins and the client takes its access token.

A refresh happens before a client is handed out when the access token expires within
REFRESH_MARGIN or its expiry is unknown, and once more during the client's lifetime when AH
rejects the access token of a data request (see AHClient.reauthorize).

A failed refresh is stored on the account as refresh_failed_at and refresh_failure and logged
as a warning, without tokens. When AH says it no longer accepts the refresh token, the
account is marked needs_relink. When AH cannot be reached, answers 429 or 5xx, or refuses for
another reason, the account stays linked and the next run tries again. last_sync_error gets
a plain-English reason.
"""

import json
import logging
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import httpx
from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert

from bonnetje.ah.client import AHAuthError, AHClient, AHError, AHUnavailable, TokenSet
from bonnetje.ah.device import DeviceProfile, pick_device_profile, to_platform
from bonnetje.config import Settings
from bonnetje.crypto import decrypt, encrypt
from bonnetje.db.engine import user_session
from bonnetje.db.models import AhAccount
from bonnetje.sync.lock import is_held

log = logging.getLogger("bonnetje.sync.tokens")

REFRESH_MARGIN = timedelta(days=1)
LOGIN_EXPIRED = "AH login expired"
MAX_REASON_CHARS = 120

Trigger = Literal["expiry", "rejected"]
FailureKind = Literal["rejected", "unavailable", "refused"]


class AccountNotLinked(Exception):
    """The user has no AH account linked."""


class LoginExpired(AHAuthError):
    """AH no longer accepts the account's refresh token; the account needs a new link.

    The message is the plain-English reason stored as last_sync_error.
    """


class RefreshFailed(AHError):
    """The tokens could not be refreshed, but the account stays linked and is tried again.

    The message is the plain-English reason stored as last_sync_error.
    """


@dataclass(frozen=True)
class _Stored:
    access_token: str
    refresh_token: str
    # The stored ciphertext, which tells whether the tokens changed since they were read.
    refresh_token_enc: str


async def link_account(
    user_id: UUID, tokens: TokenSet, settings: Settings, device: DeviceProfile | None = None
) -> None:
    """Store a user's AH tokens, encrypted, and mark the account usable.

    Tokens are encrypted with the key from the process settings, the same key
    authorized_client decrypts them with. The account's platform and device profile are
    replaced by those of the login, so relinking gives it a new profile. Linking does not
    wait for the account lock: a refresh running at the same time sees the new refresh
    token and leaves it in place.

    :param user_id: The user linking the account.
    :param tokens: The tokens from the AH login.
    :param settings: The app settings.
    :param device: The device profile the login was made with; a new iPhone profile is
        picked if omitted.
    """
    device = device or pick_device_profile()
    values = {
        "access_token_enc": encrypt(tokens.access_token),
        "refresh_token_enc": encrypt(tokens.refresh_token),
        "access_expires_at": tokens.expires_at,
        "member_id": tokens.member_id,
        "status": "ok",
        "last_sync_error": None,
        "platform": device.platform,
        "device_model": device.model,
        "device_os": device.os_version,
        "installation_id": device.installation_id or str(uuid.uuid4()),
    }
    async with user_session(user_id) as session:
        statement = insert(AhAccount).values(user_id=user_id, **values)
        await session.execute(
            statement.on_conflict_do_update(index_elements=[AhAccount.user_id], set_=values)
        )


async def authorized_client(
    user_id: UUID,
    settings: Settings,
    *,
    path: str,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> AHClient:
    """Return an AH client with the user's access token, refreshed first when needed.

    The token is refreshed when it expires within REFRESH_MARGIN or its expiry is unknown,
    and again, once, when AH rejects it during the client's lifetime. Rotated tokens are
    committed as soon as AH returns them. An account without a device profile or
    installation id is given one, committed before the first request. Call it while holding
    the user's account lock and keep holding it while using the client. The caller closes
    the client.

    :param user_id: The account's user.
    :param settings: The app settings.
    :param path: The code path asking, stored with a failed refresh.
    :param http: Optional HTTP client for the AH requests.
    :param now: The current time; defaults to the clock.
    :return: The client.
    :raises RuntimeError: If the current task does not hold the user's account lock.
    :raises AccountNotLinked: If the user has no AH account.
    :raises LoginExpired: If AH no longer accepts the refresh token. The account is marked
        needs_relink.
    :raises RefreshFailed: If the refresh failed otherwise. The account stays linked.
    """
    if not is_held(user_id):
        raise RuntimeError("authorized_client needs the user's account lock")
    now = now or datetime.now(UTC)
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        if account is None:
            raise AccountNotLinked(str(user_id))
        access_token = decrypt(account.access_token_enc)
        expires_at = account.access_expires_at
        platform = to_platform(account.platform)
        if account.device_model is None or account.device_os is None:
            device = pick_device_profile(platform)
            account.device_model, account.device_os = device.model, device.os_version
        else:
            device = DeviceProfile(account.device_model, account.device_os, platform)
        if account.installation_id is None:
            account.installation_id = str(uuid.uuid4())
        device = replace(device, installation_id=account.installation_id)
    client = AHClient(settings, access_token=access_token, http=http, device=device)

    async def after_rejection() -> None:
        await refresh_tokens(client, user_id, path=path, trigger="rejected")

    client.reauthorize = after_rejection
    try:
        if expires_at is None or expires_at - now < REFRESH_MARGIN:
            await refresh_tokens(client, user_id, path=path, trigger="expiry")
    except BaseException:
        await client.aclose()
        raise
    return client


async def refresh_tokens(
    client: AHClient,
    user_id: UUID,
    *,
    path: str,
    trigger: Trigger,
) -> None:
    """Refresh the stored tokens and give the client the new access token.

    The stored tokens are read again first. When their access token is no longer the
    client's, the account was linked again since the client was made: the client takes the
    stored access token and nothing is refreshed. Otherwise the stored refresh token is sent,
    and the rotated tokens are written unless the account was linked again meanwhile.

    :param client: The client to refresh with; its access token is replaced.
    :param user_id: The account's user, whose account lock the caller holds.
    :param path: The code path asking, stored with a failure.
    :param trigger: expiry when the access token is (nearly) expired, rejected when AH
        rejected it.
    :raises RuntimeError: If the caller does not hold the user's account lock.
    :raises AccountNotLinked: If the account was unlinked.
    :raises LoginExpired: If AH no longer accepts the refresh token. The account is marked
        needs_relink.
    :raises RefreshFailed: If AH cannot be reached or refuses the refresh otherwise.
    """
    if not is_held(user_id):
        raise RuntimeError("refresh_tokens needs the user's account lock")
    stored = await _read(user_id)
    if stored.access_token != client.access_token:
        log.info("AH account of user %s was linked again; using its new token", user_id)
        client.access_token = stored.access_token
        return
    try:
        tokens = await client.refresh(stored.refresh_token)
    except AHError as error:
        await _failed(client, user_id, stored, error, path, trigger)
        return
    written = await _write_if_unchanged(
        user_id,
        stored,
        access_token_enc=encrypt(tokens.access_token),
        refresh_token_enc=encrypt(tokens.refresh_token),
        access_expires_at=tokens.expires_at,
    )
    if written:
        client.access_token = tokens.access_token
        log.info("refreshed the AH tokens of user %s (%s, %s)", user_id, path, trigger)
    else:
        client.access_token = (await _read(user_id)).access_token
        log.info("AH account of user %s was linked again during a refresh", user_id)


async def _failed(
    client: AHClient,
    user_id: UUID,
    stored: _Stored,
    error: AHError,
    path: str,
    trigger: Trigger,
) -> None:
    """Store and log a failed refresh, mark the account, and raise the plain-English error.

    When the account was linked again during the refresh, the failure belongs to the old
    login: it is still stored, the client takes the new access token and nothing is raised.

    :raises LoginExpired: If AH rejected the refresh token.
    :raises RefreshFailed: For any other failure.
    """
    kind: FailureKind = (
        "rejected"
        if isinstance(error, AHAuthError)
        else "unavailable"
        if isinstance(error, AHUnavailable)
        else "refused"
    )
    diagnostics = refresh_diagnostics(error, path, trigger, kind)
    reason = failure_reason(error, kind)
    log.warning(
        "AH token refresh failed for user %s: %s", user_id, json.dumps(diagnostics, sort_keys=True)
    )
    async with user_session(user_id) as session:
        await session.execute(
            update(AhAccount)
            .where(AhAccount.user_id == user_id)
            .values(refresh_failed_at=func.now(), refresh_failure=diagnostics)
        )
    values: dict[str, Any] = {"last_sync_error": reason}
    if kind == "rejected":
        values["status"] = "needs_relink"
    if not await _write_if_unchanged(user_id, stored, **values):
        client.access_token = (await _read(user_id)).access_token
        log.info("AH account of user %s was linked again during a failed refresh", user_id)
        return
    if kind == "rejected":
        raise LoginExpired(reason) from error
    raise RefreshFailed(reason) from error


def refresh_diagnostics(
    error: AHError, path: str, trigger: Trigger, kind: FailureKind
) -> dict[str, Any]:
    """Describe a failed refresh for refresh_failure and the log, without tokens.

    :param error: What the refresh raised; its details never hold tokens.
    :param path: The code path that refreshed.
    :param trigger: Why it refreshed.
    :param kind: rejected when AH no longer accepts the refresh token, unavailable when AH
        could not be reached or answered 429 or 5xx, refused for any other error answer.
    :return: path, trigger, kind, status, code, message and earlier (the problem of an
        earlier attempt, when the refresh was retried); unknown values are None.
    """
    return {
        "path": path,
        "trigger": trigger,
        "kind": kind,
        "status": error.status,
        "code": error.code,
        "message": error.detail,
        "earlier": error.earlier,
    }


def failure_reason(error: AHError, kind: FailureKind) -> str:
    """Return the plain-English reason for last_sync_error.

    :param error: What the refresh raised.
    :param kind: How it failed, as for refresh_diagnostics.
    :return: The reason, naming what AH said and what happens next.
    """
    said = (error.detail or error.code or "")[:MAX_REASON_CHARS]
    if kind == "rejected":
        answer = f"HTTP {error.status}: {said}" if said else f"HTTP {error.status}"
        return f"{LOGIN_EXPIRED}: AH no longer accepts it ({answer}). Link your AH account again."
    if kind == "unavailable":
        problem = error.detail or "no answer"
        return (
            f"Could not renew the AH login because AH did not answer ({problem})."
            " It is tried again on the next sync."
        )
    answer = f"HTTP {error.status}: {said}" if said else f"HTTP {error.status}"
    return (
        f"Could not renew the AH login: AH refused ({answer}). It is tried again on the next sync."
    )


async def _read(user_id: UUID) -> _Stored:
    async with user_session(user_id) as session:
        account = await session.get(AhAccount, user_id)
        if account is None:
            raise AccountNotLinked(str(user_id))
        return _Stored(
            access_token=decrypt(account.access_token_enc),
            refresh_token=decrypt(account.refresh_token_enc),
            refresh_token_enc=account.refresh_token_enc,
        )


async def _write_if_unchanged(user_id: UUID, stored: _Stored, **values: Any) -> bool:
    """Update the account while its refresh token is still the one read.

    :return: Whether the row was updated; False when the account was linked again or
        unlinked since.
    """
    async with user_session(user_id) as session:
        result = await session.execute(
            update(AhAccount)
            .where(
                AhAccount.user_id == user_id,
                AhAccount.refresh_token_enc == stored.refresh_token_enc,
            )
            .values(**values)
            .returning(AhAccount.user_id)
        )
        return result.first() is not None
