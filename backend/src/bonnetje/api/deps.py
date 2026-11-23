"""FastAPI dependencies shared by the /api routes."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api.auth import SESSION_COOKIE, request_settings, set_session_cookie, use_session
from bonnetje.api.errors import ApiError
from bonnetje.db.engine import user_session
from bonnetje.db.models import HouseholdMember

__all__ = [
    "ApiError",
    "CurrentUser",
    "Db",
    "current_user",
    "db",
    "renewed_cookie_middleware",
    "require_csrf",
    "resolve_scope",
    "visible_user_ids",
]

CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "bonnetje"
SAFE_METHODS = frozenset({"GET", "HEAD"})


async def current_user(request: Request) -> UUID:
    """Return the logged-in user from the session cookie.

    Using a session renews it (see use_session). A renewal is noted on the request, and
    renewed_cookie_middleware then puts the session cookie on whatever response goes out,
    so the browser's copy lasts as long as the session.

    :param request: The request.
    :return: The user id.
    :raises ApiError: 401 not_authenticated without a valid, unexpired session.
    """
    token = request.cookies.get(SESSION_COOKIE)
    settings = await request_settings(request)
    used = await use_session(token, settings.session_days) if token else None
    if used is None:
        raise ApiError(401, "not_authenticated", "Not authenticated")
    user_id, renewed = used
    if renewed and token:
        request.state.renewed_session = (settings, token)
    return user_id


async def renewed_cookie_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Put a renewed session's cookie on the response, whatever the route returned.

    A response that already sets the session cookie (a new login, a deleted account) keeps
    its own.

    :param request: The request.
    :param call_next: The rest of the app.
    :return: The response.
    """
    response = await call_next(request)
    renewed = getattr(request.state, "renewed_session", None)
    if renewed is not None:
        prefix = f"{SESSION_COOKIE}="
        if not any(value.startswith(prefix) for value in response.headers.getlist("set-cookie")):
            settings, token = renewed
            set_session_cookie(response, settings, token)
    return response


async def db(user_id: Annotated[UUID, Depends(current_user)]) -> AsyncIterator[AsyncSession]:
    """Open a transaction for the logged-in user, so row-level security applies.

    :param user_id: The logged-in user.
    :return: The session. It commits when the route returns and rolls back on error.
    """
    async with user_session(user_id) as session:
        yield session


CurrentUser = Annotated[UUID, Depends(current_user)]
# Scope "function" commits before the response is sent, so a failed commit is not
# reported as success.
Db = Annotated[AsyncSession, Depends(db, scope="function")]


def require_csrf(request: Request) -> None:
    """Refuse a state-changing request that lacks the app's custom header.

    A cross-site form or link cannot set this header, and a cross-site script cannot
    send it without a CORS preflight, which this app never allows.

    :param request: The request.
    :raises ApiError: 403 csrf when a non-GET request lacks X-Requested-With: bonnetje.
    """
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise ApiError(403, "csrf", f"Missing {CSRF_HEADER} header")


async def resolve_scope(scope: str, user_id: UUID, session: AsyncSession) -> list[UUID]:
    """Turn a scope parameter into the user ids whose data it covers.

    :param scope: "me" or "household:<uuid>".
    :param user_id: The caller.
    :param session: A session for the caller.
    :return: [caller] for "me"; the household's members for a household scope.
    :raises ApiError: 404 not_found when the scope is malformed or the caller is not a
        member of the household.
    """
    if scope == "me":
        return [user_id]
    kind, _, raw_id = scope.partition(":")
    if kind == "household":
        try:
            household_id = UUID(raw_id)
        except ValueError:
            household_id = None
        if household_id is not None:
            members = list(
                (
                    await session.execute(
                        select(HouseholdMember.user_id)
                        .where(HouseholdMember.household_id == household_id)
                        .order_by(HouseholdMember.joined_at, HouseholdMember.user_id)
                    )
                ).scalars()
            )
            if user_id in members:
                return members
    raise ApiError(404, "not_found", "Scope not found")


async def visible_user_ids(user_id: UUID, session: AsyncSession) -> list[UUID]:
    """Return the users whose receipts the caller may read.

    :param user_id: The caller.
    :param session: A session for the caller.
    :return: The caller and everyone who shares a household with them.
    """
    households = select(HouseholdMember.household_id).where(HouseholdMember.user_id == user_id)
    members = await session.execute(select(HouseholdMember.user_id).where(HouseholdMember.household_id.in_(households)))
    return [user_id, *{member for member in members.scalars() if member != user_id}]
