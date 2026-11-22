"""The user's whole account: a full export, and deletion."""

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from bonnetje.account_export import stream_export
from bonnetje.api import schemas
from bonnetje.api.auth import SESSION_COOKIE, request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError, raised_code
from bonnetje.db.models import AppUser

router = APIRouter()

FALLBACK_CONFIRMATION = "delete my account"


def confirmation_text(user: AppUser) -> str:
    """Return what a user types to confirm deleting their account.

    :param user: The user.
    :return: Their email address; without one, their display name; without that,
        FALLBACK_CONFIRMATION.
    """
    return user.email or user.display_name or FALLBACK_CONFIRMATION


@router.get("/account/export")
async def export_account(user_id: CurrentUser) -> StreamingResponse:
    """Download everything the user owns as a ZIP of JSON files and a CSV.

    The ZIP is built while it is sent; see bonnetje.account_export for its files. Only the
    user's own data is in it, and the budgets of their households.

    :param user_id: The logged-in user.
    :return: The ZIP. It is sent as it is built, so a failure part way cuts the download short
        and the file does not open.
    """
    return StreamingResponse(
        stream_export(user_id),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="bonnetje-export.zip"',
            # The ZIP is compressed already; this keeps the gzip middleware away from it.
            "Content-Encoding": "identity",
            "Cache-Control": "no-store",
        },
    )


@router.delete("/account", status_code=204)
async def delete_account(
    body: schemas.AccountDelete, request: Request, user_id: CurrentUser, session: Db
) -> Response:
    """Delete the user and all their data.

    This removes the AH tokens, receipts, groups, overrides, budgets, notification settings,
    sync jobs and sessions. In each household the user is in, a last owner hands it to the
    member who joined first, or deletes it when nobody else is in it. A household the user
    created but left gets a remaining member as creator. The shared product and category data
    stays.

    :param body: confirm, which must be the user's email address (or, without one, their
        display name, or "delete my account" without that), compared without regard to case
        or surrounding spaces.
    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty response that also clears the session cookie.
    :raises ApiError: 401 not_authenticated when the user no longer exists; 422
        confirmation_mismatch when confirm is not what the user has to type; 409 last_admin
        when the user is the only active admin and other users exist.
    """
    user = await session.get(AppUser, user_id)
    if user is None:
        raise ApiError(401, "not_authenticated", "Not authenticated")
    if body.confirm.strip().casefold() != confirmation_text(user).strip().casefold():
        raise ApiError(
            422, "confirmation_mismatch", "Type your email address or name to delete your account"
        )
    if await session.scalar(text("select bonnetje_is_last_admin()")):
        raise ApiError(409, "last_admin", "Make another user admin first")
    try:
        # The function checks again with the admin rows locked, for a delete running at the
        # same time.
        await session.execute(text("select bonnetje_delete_account()"))
    except DBAPIError as exc:
        if raised_code(exc, ["last_admin"]):
            raise ApiError(409, "last_admin", "Make another user admin first") from None
        raise
    settings = await request_settings(request)
    request.session.clear()
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.auth_mode != "dev",
    )
    return response
