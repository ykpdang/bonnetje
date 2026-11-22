"""The logged-in user: GET /api/me and POST /api/me/password."""

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from bonnetje import throttle
from bonnetje.api import schemas
from bonnetje.api.auth import request_settings, set_session_cookie, start_session
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError, raised_code
from bonnetje.api.local_auth import client_address_key, require_good_password, too_many_attempts
from bonnetje.db.engine import user_session
from bonnetje.db.models import AppUser, Household, HouseholdMember
from bonnetje.passwords import hash_password_async, verify_password_async

router = APIRouter()


@router.get("/me")
async def me(user_id: CurrentUser, session: Db) -> schemas.Me:
    """Return the logged-in user, how they can log in, and their households with their role.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The user.
    :raises ApiError: 401 not_authenticated when the user no longer exists.
    """
    user = await session.get(AppUser, user_id)
    if user is None:
        raise ApiError(401, "not_authenticated", "Not authenticated")
    has_password = await session.scalar(text("select bonnetje_my_password_hash() is not null"))
    rows = await session.execute(
        select(Household.id, Household.name, HouseholdMember.role)
        .join(HouseholdMember, HouseholdMember.household_id == Household.id)
        .where(HouseholdMember.user_id == user_id)
        .order_by(Household.name, Household.id)
    )
    return schemas.Me(
        id=user.id,
        email=user.email,
        display_name=user.display_name or user.username or "",
        username=user.username,
        is_admin=user.is_admin,
        has_password=bool(has_password),
        has_oidc=user.oidc_issuer is not None,
        households=[schemas.MeHousehold(id=row.id, name=row.name, role=row.role) for row in rows],
    )


@router.post("/me/password")
async def change_password(
    body: schemas.PasswordChange, request: Request, response: Response, user_id: CurrentUser
) -> schemas.LoginResult:
    """Change the password of a local account.

    Every session of the user ends, this one included; the response carries a new session
    cookie. Each attempt counts as a login attempt for the account, so wrong current
    passwords and failed logins share one lock. Requests are delayed per client address
    like logins.

    :param body: The current and the new password.
    :param request: The request.
    :param response: The response, to set the new session cookie on.
    :param user_id: The logged-in user.
    :return: status "ok".
    :raises ApiError: 409 no_password when the user has no password (OIDC only); 429
        too_many_attempts while the account is locked; 400 wrong_password; 422 when the new
        password breaks a rule.
    """
    await throttle.slow_down(client_address_key(request))
    async with user_session(user_id) as session:
        current = await session.scalar(text("select bonnetje_my_password_hash()"))
        user = await session.get(AppUser, user_id)
    if current is None or user is None:
        raise ApiError(409, "no_password", "This account logs in without a password")
    require_good_password(body.new_password, (user.username, user.email, user.display_name))
    key = throttle.account_key(user_id)
    wait = await throttle.reserve(key)
    if wait:
        raise too_many_attempts(wait, "Too many wrong passwords. Try again later.")
    if not (await verify_password_async(current, body.current_password))[0]:
        raise ApiError(400, "wrong_password", "The current password is wrong")
    await throttle.clear(key)
    new_hash = await hash_password_async(body.new_password)
    try:
        async with user_session(user_id) as session:
            await session.execute(
                text("select bonnetje_change_password(:hash)"), {"hash": new_hash}
            )
    except DBAPIError as exc:
        if raised_code(exc, ["no_password"]):
            raise ApiError(409, "no_password", "This account logs in without a password") from exc
        raise
    settings = await request_settings(request)
    token = await start_session(user_id, session_days=settings.session_days)
    set_session_cookie(response, settings, token)
    return schemas.LoginResult(status="ok")
