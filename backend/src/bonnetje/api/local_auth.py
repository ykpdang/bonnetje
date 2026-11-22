"""Local accounts: password login, first-admin setup, registration and password resets.

These routes exist in normal mode; the local-account ones answer 404 when
BONNETJE_AUTH_LOCAL is off. Login failures all get the same answer, whether the name is
unknown, the password wrong or the account disabled. Logins are throttled per account (a
lock) and per client address (a delay); setup, registration, link checks and password
resets are delayed per client address too (see throttle). Login names are compared in the
form bonnetje.login_names gives them. Passwords are hashed and checked in a worker thread
(see passwords), and only after the cheap checks have passed: the invite or reset link,
open registration, and the setup token. Every successful login starts a new session and
deletes the one the browser sent.
"""

from collections.abc import Iterable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from bonnetje import throttle
from bonnetje.api import schemas
from bonnetje.api.auth import (
    SESSION_COOKIE,
    SETUP_MARK,
    AccountDisabled,
    create_first_admin,
    hash_token,
    needs_setup,
    request_settings,
    set_session_cookie,
    setup_token_matches,
    start_session,
)
from bonnetje.api.errors import ApiError, raised_code
from bonnetje.config import Settings
from bonnetje.db.engine import system_session
from bonnetje.login_names import normalize_name, normalize_optional
from bonnetje.passwords import (
    DUMMY_HASH,
    MAX_PASSWORD_CHARS,
    MIN_PASSWORD_CHARS,
    hash_password_async,
    password_problem,
    verify_password_async,
)

router = APIRouter(prefix="/auth")

PASSWORD_MESSAGES = {
    "password_too_short": f"Use at least {MIN_PASSWORD_CHARS} characters",
    "password_too_long": f"Use at most {MAX_PASSWORD_CHARS} characters",
    "password_too_common": "This password is too common",
    "password_matches_name": "The password may not be your username, email or name",
}
NAME_CONSTRAINTS = ("app_user_username_key", "app_user_local_email_key")
OK = schemas.LoginResult(status="ok")


def require_good_password(password: str, names: Iterable[str | None]) -> None:
    """Refuse a new password that breaks a password rule.

    :param password: The new password.
    :param names: The account's username, email and display name.
    :raises ApiError: 422 with the rule as code: password_too_short, password_too_long,
        password_too_common or password_matches_name.
    """
    problem = password_problem(password, names)
    if problem is not None:
        raise ApiError(422, problem, PASSWORD_MESSAGES[problem])


def name_taken(exc: IntegrityError) -> ApiError | None:
    """Turn a clash with another account's username or email into an API error.

    :param exc: The integrity error.
    :return: 409 name_taken, or None when the error is about something else.
    """
    if raised_code(exc, NAME_CONSTRAINTS):
        return ApiError(409, "name_taken", "That username or email is already in use")
    return None


def client_address_key(request: Request) -> str:
    """Return the throttle key of the client that sent a request.

    :param request: The request; its client address is the one the trusted proxies passed
        on, or the peer's.
    :return: The address key.
    """
    return throttle.address_key(request.client.host if request.client else None)


def too_many_attempts(seconds: int, message: str) -> ApiError:
    """Return the answer to an attempt refused while its account is locked.

    :param seconds: How long the lock lasts.
    :param message: What to tell the user.
    :return: 429 too_many_attempts with Retry-After.
    """
    return ApiError(429, "too_many_attempts", message, headers={"Retry-After": str(seconds)})


async def _local_settings(request: Request) -> Settings:
    settings = await request_settings(request)
    if not settings.local_enabled:
        raise ApiError(404, "not_found", "Not Found")
    return settings


LocalSettings = Annotated[Settings, Depends(_local_settings)]


async def _log_in(request: Request, response: Response, settings: Settings, user_id: UUID) -> None:
    token = await start_session(
        user_id, request.cookies.get(SESSION_COOKIE), session_days=settings.session_days
    )
    set_session_cookie(response, settings, token)


def _invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials", "Wrong username or password")


def _token_invalid() -> ApiError:
    return ApiError(410, "token_invalid", "This link is invalid, used or expired")


async def _check_setup(settings: Settings, token: str) -> None:
    if not await needs_setup():
        raise ApiError(409, "setup_done", "This instance is already set up")
    if not await setup_token_matches(settings, token):
        raise ApiError(403, "setup_token_invalid", "The setup token is not right")


@router.post("/local/login")
async def local_login(
    body: schemas.LocalLogin, request: Request, response: Response, settings: LocalSettings
) -> schemas.LoginResult:
    """Log in with a username or email and a password.

    The attempt is counted for the account (or, for an unknown name, for that name) before
    the password is checked, and refused while the account is locked.

    :param body: The login name and password.
    :param request: The request, for the client address and the current session cookie.
    :param response: The response, to set the session cookie on.
    :param settings: The configuration.
    :return: status "ok".
    :raises ApiError: 401 invalid_credentials for an unknown name, a wrong password or a
        disabled account; 429 too_many_attempts with Retry-After while the account (or the
        unknown name) is locked after failed logins.
    """
    address = client_address_key(request)
    await throttle.slow_down(address)
    identifier = normalize_name(body.identifier)
    async with system_session() as session:
        row = (
            await session.execute(
                text("select user_id, password_hash from bonnetje_login_lookup(:identifier)"),
                {"identifier": identifier},
            )
        ).first()
    key = throttle.account_key(row.user_id) if row else throttle.name_key(identifier)
    wait = await throttle.reserve(key)
    if wait:
        raise too_many_attempts(wait, "Too many failed logins. Try again later.")
    matches, stale = await verify_password_async(
        row.password_hash if row else DUMMY_HASH, body.password
    )
    if row is None or not matches:
        raise _invalid_credentials()
    if stale:
        new_hash = await hash_password_async(body.password)
        async with system_session() as session:
            await session.execute(
                text("select bonnetje_rehash_password(:id, :old, :new)"),
                {"id": row.user_id, "old": row.password_hash, "new": new_hash},
            )
    try:
        await _log_in(request, response, settings, row.user_id)
    except AccountDisabled as exc:
        raise _invalid_credentials() from exc
    await throttle.clear(key)
    await throttle.release(address)
    return OK


@router.post("/setup", status_code=201)
async def setup(
    body: schemas.Setup, request: Request, response: Response, settings: LocalSettings
) -> schemas.LoginResult:
    """Create the first admin as a local account and log them in.

    Works only while no user exists, and only with the setup token from the log (or
    BONNETJE_SETUP_TOKEN). The stored setup token stops working once the admin exists.

    :param body: The setup token and the new account.
    :param request: The request.
    :param response: The response, to set the session cookie on.
    :param settings: The configuration.
    :return: status "ok".
    :raises ApiError: 409 setup_done when a user exists; 403 setup_token_invalid; 422 when
        the password breaks a rule.
    """
    await throttle.slow_down(client_address_key(request))
    await _check_setup(settings, body.token)
    require_good_password(body.password, (body.username, body.email, body.display_name))
    user_id = await create_first_admin(
        username=body.username,
        email=body.email,
        name=body.display_name or body.username,
        password_hash=await hash_password_async(body.password),
    )
    await _log_in(request, response, settings, user_id)
    return OK


@router.post("/setup/oidc")
async def setup_oidc(body: schemas.OidcSetup, request: Request) -> schemas.Redirect:
    """Allow the next OIDC login in this browser to create the first admin.

    The signed login cookie keeps the sha256 of the setup token, and the OIDC callback
    checks it against the setup token again, so a cookie signed with the session secret
    alone does not allow it.

    :param body: The setup token.
    :param request: The request; the permission is kept in its signed login cookie.
    :return: Where to send the browser to log in.
    :raises ApiError: 404 when OIDC is off; 409 setup_done when a user exists; 403
        setup_token_invalid.
    """
    settings = await request_settings(request)
    if not settings.oidc_enabled:
        raise ApiError(404, "not_found", "Not Found")
    await throttle.slow_down(client_address_key(request))
    await _check_setup(settings, body.token)
    request.session[SETUP_MARK] = hash_token(body.token)
    return schemas.Redirect(redirect="/auth/login")


@router.post("/register", status_code=201)
async def register(
    body: schemas.Register, request: Request, response: Response, settings: LocalSettings
) -> schemas.LoginResult:
    """Create a local account with an invite, or without one when registration is open.

    The email of a registered account counts as unverified.

    :param body: The invite token, if any, and the new account.
    :param request: The request.
    :param response: The response, to set the session cookie on.
    :param settings: The configuration.
    :return: status "ok"; the new user is logged in.
    :raises ApiError: 403 registration_closed without an invite while registration is
        closed; 410 token_invalid for an unknown, used or expired invite; 409 name_taken
        when the username or email belongs to another account; 422 when the password
        breaks a rule.
    """
    await throttle.slow_down(client_address_key(request))
    require_good_password(body.password, (body.username, body.email, body.display_name))
    invite = hash_token(body.invite) if body.invite else None
    async with system_session() as session:
        if invite is not None:
            kind = await session.scalar(
                text("select kind from bonnetje_check_token(:hash)"), {"hash": invite}
            )
            if kind != "invite":
                raise _token_invalid()
        elif not await session.scalar(text("select registration_open from instance_setting")):
            raise ApiError(403, "registration_closed", "Registration needs an invite")
    password_hash = await hash_password_async(body.password)
    try:
        async with system_session() as session:
            user_id = (
                await session.execute(
                    text(
                        "select bonnetje_register(:invite, :username, :username_normalized,"
                        " :email, :email_normalized, :name, :hash)"
                    ),
                    {
                        "invite": invite,
                        "username": body.username,
                        "username_normalized": normalize_name(body.username),
                        "email": body.email,
                        "email_normalized": normalize_optional(body.email),
                        "name": body.display_name or body.username,
                        "hash": password_hash,
                    },
                )
            ).scalar_one()
    except IntegrityError as exc:
        if (error := name_taken(exc)) is not None:
            raise error from exc
        raise
    except DBAPIError as exc:
        code = raised_code(exc, ["token_invalid", "registration_closed"])
        if code == "token_invalid":
            raise _token_invalid() from exc
        if code == "registration_closed":
            raise ApiError(403, "registration_closed", "Registration needs an invite") from exc
        raise
    await _log_in(request, response, settings, user_id)
    return OK


@router.post("/token/check")
async def check_token(
    body: schemas.TokenCheck, request: Request, settings: LocalSettings
) -> schemas.TokenInfo:
    """Tell whether an invite or password link still works, before its form is filled in.

    :param body: The token from the link.
    :param request: The request.
    :param settings: The configuration.
    :return: The kind of link and when it expires.
    :raises ApiError: 410 token_invalid when it is unknown, used or expired.
    """
    await throttle.slow_down(client_address_key(request))
    async with system_session() as session:
        row = (
            await session.execute(
                text("select kind, expires_at from bonnetje_check_token(:hash)"),
                {"hash": hash_token(body.token)},
            )
        ).first()
    if row is None:
        raise _token_invalid()
    return schemas.TokenInfo(kind=row.kind, expires_at=row.expires_at)


@router.post("/password-reset")
async def password_reset(
    body: schemas.PasswordReset, request: Request, response: Response, settings: LocalSettings
) -> schemas.LoginResult:
    """Set a password with a reset link, end the user's sessions and log them in.

    :param body: The token from the link and the new password.
    :param request: The request.
    :param response: The response, to set the session cookie on.
    :param settings: The configuration.
    :return: status "ok".
    :raises ApiError: 410 token_invalid for an unknown, used or expired link; 422 when the
        password breaks a rule, including being the user's username, email or name; 403
        account_disabled when the user is disabled (the password is set all the same).
    """
    await throttle.slow_down(client_address_key(request))
    token_hash = hash_token(body.token)
    async with system_session() as session:
        names = (
            await session.execute(
                text("select username, email, display_name from bonnetje_reset_names(:hash)"),
                {"hash": token_hash},
            )
        ).first()
    if names is None:
        raise _token_invalid()
    require_good_password(body.password, (names.username, names.email, names.display_name))
    password_hash = await hash_password_async(body.password)
    try:
        async with system_session() as session:
            user_id = (
                await session.execute(
                    text("select bonnetje_use_reset(:hash, :password)"),
                    {"hash": token_hash, "password": password_hash},
                )
            ).scalar_one()
    except DBAPIError as exc:
        if raised_code(exc, ["token_invalid"]):
            raise _token_invalid() from exc
        raise
    try:
        await _log_in(request, response, settings, user_id)
    except AccountDisabled as exc:
        raise ApiError(403, "account_disabled", "This account is disabled") from exc
    return OK
