"""The user's AH account: status, linking by pasted login code, unlinking, and sync."""

import json
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah.client import AHClient, AHError, AHUnavailable
from bonnetje.ah.device import pick_device_profile, to_platform
from bonnetje.ah.login_code import NoCodeFound, find_login_code
from bonnetje.ah.queries import login_url
from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError
from bonnetje.config import Settings
from bonnetje.db.models import AhAccount
from bonnetje.sync.jobs import enqueue_sync, job_status
from bonnetje.sync.tokens import link_account

router = APIRouter()

MAX_BODY_BYTES = 2 * 1024 * 1024
_TOO_LARGE = ApiError(413, "payload_too_large", "The pasted text is larger than 2 MB")


async def _account(user_id: UUID, session: AsyncSession, settings: Settings) -> schemas.AhAccount:
    account = await session.get(AhAccount, user_id)
    state, done, total = await job_status(user_id)
    return schemas.AhAccount(
        status="not_linked"
        if account is None
        else cast(Literal["ok", "needs_relink"], account.status),
        platform=None if account is None else to_platform(account.platform),
        last_sync_at=None if account is None else account.last_sync_at,
        last_sync_error=None if account is None else account.last_sync_error,
        last_sync_warning=None if account is None else account.last_sync_warning,
        sync=schemas.SyncStatus(
            state=cast(Literal["idle", "queued", "running"], state), done=done, total=total
        ),
        login_urls=schemas.LoginUrls(
            ios=login_url(settings, "ios"), android=login_url(settings, "android")
        ),
    )


async def _read_body(request: Request) -> bytes:
    """Read the request body, refusing more than MAX_BODY_BYTES.

    :param request: The request.
    :return: The body.
    :raises ApiError: 413 payload_too_large when the body is over the limit, whether the
        client declares its size or streams it.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _TOO_LARGE
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise _TOO_LARGE
    return bytes(body)


def _parse_link(body: bytes) -> schemas.AhLink:
    try:
        return schemas.AhLink.model_validate(json.loads(body))
    except ValueError as exc:
        # The message never repeats the pasted text.
        raise ApiError(
            422, "invalid_request", 'Body must be JSON like {"text": "...", "platform": "ios"}'
        ) from exc


@router.get("/ah-account")
async def get_ah_account(request: Request, user_id: CurrentUser, session: Db) -> schemas.AhAccount:
    """Return the state of the user's AH account and sync.

    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The account; status not_linked when none is linked.
    """
    return await _account(user_id, session, await request_settings(request))


@router.post("/ah-account/link")
async def link_ah_account(request: Request, user_id: CurrentUser, session: Db) -> schemas.AhAccount:
    """Link or relink the AH account from pasted text holding the login code.

    The text is read, searched for the code and dropped; it is never stored or logged. The
    code is exchanged with the client id of the chosen platform, and the account stores that
    platform and a new device profile of it. A sync is queued.

    :param request: The request, with JSON body {"text": ..., "platform": "ios" or "android"}
        of at most 2 MB; platform defaults to ios.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The account.
    :raises ApiError: 413 payload_too_large, 422 invalid_request, 422 no_code_found,
        422 code_exchange_failed when AH refuses the code, or 503 ah_unavailable when AH
        cannot be reached or keeps failing.
    """
    settings = await request_settings(request)
    link = _parse_link(await _read_body(request))
    try:
        code = find_login_code(link.text)
    except NoCodeFound:
        raise ApiError(422, "no_code_found", "No AH login code found in the pasted text") from None
    device = pick_device_profile(link.platform)
    client = AHClient(settings, device=device)
    try:
        tokens = await client.exchange_code(code)
    except AHUnavailable:
        raise ApiError(
            503,
            "ah_unavailable",
            "AH is not reachable right now, try again in a few minutes",
        ) from None
    except AHError:
        raise ApiError(
            422,
            "code_exchange_failed",
            "AH did not accept the code. Did you pick the right phone type? Log in again"
            " with that phone type's link and paste a new code",
        ) from None
    finally:
        await client.aclose()
    await link_account(user_id, tokens, settings, device)
    await enqueue_sync(user_id)
    return await _account(user_id, session, settings)


@router.delete("/ah-account", status_code=204)
async def unlink_ah_account(user_id: CurrentUser, session: Db) -> Response:
    """Delete the user's AH tokens. Receipts stay.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty response.
    """
    await session.execute(delete(AhAccount).where(AhAccount.user_id == user_id))
    return Response(status_code=204)


@router.post("/sync", status_code=202)
async def start_sync(request: Request, user_id: CurrentUser, session: Db) -> schemas.AhAccount:
    """Queue a sync now. Does nothing extra while one is queued or running.

    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The account.
    :raises ApiError: 409 not_linked without a linked account, or when it needs a relink
        because its tokens no longer work.
    """
    account = await session.get(AhAccount, user_id)
    if account is None:
        raise ApiError(409, "not_linked", "Link your AH account first")
    if account.status != "ok":
        raise ApiError(409, "not_linked", "Link your AH account again")
    await enqueue_sync(user_id)
    return await _account(user_id, session, await request_settings(request))
