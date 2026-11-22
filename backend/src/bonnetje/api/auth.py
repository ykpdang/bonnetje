"""Login methods, server-side sessions and logout.

A session is a random token in the bonnetje_session cookie. The web_session table stores
only the token's sha256, so a database dump cannot be replayed as a login. Every login
issues a new token and deletes the session of the cookie the browser sent, if any.

In normal mode users log in with a local account (see local_auth), through OIDC, or
both, as configured. For OIDC, /auth/login sends the browser to the provider
(authorization code flow with PKCE) and /auth/callback finishes the login. In dev mode,
/auth/login logs in as one fixed local user without asking anyone, and nothing else is
offered.

While no user exists, logging in through OIDC requires the setup token first (POST
/auth/setup/oidc); that login creates the first admin. In dev mode the first dev login
creates the first admin.

The setup token is BONNETJE_SETUP_TOKEN when set. Otherwise the api makes a random one while
no user exists and stores only its sha256; creating the first admin deletes it. It does not
depend on the session secret, so knowing that secret does not allow creating the first
admin.

OIDC users' emails are stored with the provider's email_verified claim, which linking an
OIDC login to a local account requires.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import httpx
from authlib.integrations.starlette_client import (  # pyrefly: ignore[untyped-import]
    OAuthError,
    StarletteOAuth2App,
)
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import DBAPIError

from bonnetje.api import schemas
from bonnetje.api.errors import ApiError, raised_code
from bonnetje.app_settings import effective
from bonnetje.config import Settings
from bonnetje.db.engine import system_session, user_session
from bonnetje.db.models import AppUser, WebSession
from bonnetje.login_names import normalize_optional

SESSION_COOKIE = "bonnetje_session"
# A used session is extended when this long has passed since its last extension.
RENEW_AFTER = timedelta(days=1)
DEV_ISSUER = "dev"
DEV_SUBJECT = "dev"
DEV_NAME = "Dev user"
# Key in the signed login cookie that marks an OIDC login allowed to create the first admin.
# Its value is the sha256 of the setup token, checked again when the login comes back.
SETUP_MARK = "setup"

log = logging.getLogger("bonnetje.api")
router = APIRouter(prefix="/auth")


class AccountDisabled(Exception):
    """The user exists but an admin disabled them, so no session is started."""


def hash_token(token: str) -> str:
    """Return the hex sha256 of a secret token, as stored for sessions, invites and links.

    :param token: The session token from the cookie, or an invite or link token.
    :return: The hash.
    """
    return hashlib.sha256(token.encode()).hexdigest()


async def make_setup_token(*, replace: bool) -> str | None:
    """Make a random setup token and store its hash, while no user exists.

    :param replace: Replace a stored token; otherwise keep it and make none.
    :return: The new token, or None when a user exists or a token was kept.
    """
    token = secrets.token_urlsafe(32)
    async with system_session() as session:
        stored = await session.scalar(
            text("select bonnetje_set_setup_token(:hash, :replace)"),
            {"hash": hash_token(token), "replace": replace},
        )
    return token if stored else None


async def setup_hash_matches(settings: Settings, token_hash: str) -> bool:
    """Tell whether a hash is the sha256 of the current setup token.

    :param settings: The configuration.
    :param token_hash: The hex sha256 of a submitted token.
    :return: Whether it matches BONNETJE_SETUP_TOKEN when that is set, else the stored
        token; False once a user exists.
    """
    if settings.setup_token:
        return hmac.compare_digest(token_hash.encode(), hash_token(settings.setup_token).encode())
    async with system_session() as session:
        return bool(await session.scalar(text("select bonnetje_setup_token_ok(:hash)"), {"hash": token_hash}))


async def setup_token_matches(settings: Settings, token: str) -> bool:
    """Tell whether a submitted token is the current setup token.

    :param settings: The configuration.
    :param token: The submitted token.
    :return: Whether it matches.
    """
    return await setup_hash_matches(settings, hash_token(token))


async def log_setup_token(settings: Settings) -> None:
    """Log where to create the first admin, while no user exists.

    Without BONNETJE_SETUP_TOKEN, a new random token is made and printed when none is
    stored yet. A stored token is never printed again, because only its hash is kept.

    :param settings: The configuration.
    """
    if settings.auth_mode == "dev" or not await needs_setup():
        return
    url = f"{settings.public_url.rstrip('/')}/setup"
    if settings.setup_token:
        log.warning("No users yet. Create the first admin at %s with BONNETJE_SETUP_TOKEN", url)
        return
    token = await make_setup_token(replace=False)
    if token is not None:
        log.warning(
            "No users yet. Create the first admin at %s with the setup token %s (shown only this once)",
            url,
            token,
        )
    else:
        log.warning(
            "No users yet. Create the first admin at %s with the setup token printed in the"
            " log when it was made. To make a new one, run: python -m bonnetje.cli setup-token",
            url,
        )


async def needs_setup() -> bool:
    """Return whether no user exists yet.

    :return: True while app_user is empty.
    """
    async with system_session() as session:
        return bool(await session.scalar(text("select bonnetje_needs_setup()")))


async def start_session(user_id: UUID, previous_token: str | None = None, *, session_days: int) -> str:
    """Start a session for a user and record the login.

    :param user_id: The user.
    :param previous_token: The session token the browser sent, if any; that session is
        deleted.
    :param session_days: How many days the session lasts.
    :return: A new session token. Only its hash is stored.
    :raises AccountDisabled: When the user is disabled.
    """
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=session_days)
    async with system_session() as session:
        allowed = await session.scalar(text("select bonnetje_mark_login(:id)"), {"id": str(user_id)})
        if not allowed:
            raise AccountDisabled
        if previous_token:
            await session.execute(delete(WebSession).where(WebSession.token_hash == hash_token(previous_token)))
        await session.execute(
            insert(WebSession).values(token_hash=hash_token(token), user_id=user_id, expires_at=expires_at)
        )
    return token


async def complete_login(
    issuer: str,
    subject: str,
    email: str | None,
    name: str,
    *,
    session_days: int,
    email_verified: bool = False,
    previous_token: str | None = None,
) -> str:
    """Create or update the user for an external identity and start a session for them.

    The email and whether it is verified are kept only for users without a local account;
    a linked local account keeps its own email.

    :param issuer: The identity provider's issuer.
    :param subject: The user's subject at that provider.
    :param email: The user's email, if the provider gave one.
    :param name: The display name.
    :param session_days: How many days the session lasts.
    :param email_verified: Whether the provider says the email is verified.
    :param previous_token: The session token the browser sent, if any.
    :return: A new session token.
    :raises AccountDisabled: When the user is disabled.
    """
    async with system_session() as session:
        user_id = (
            await session.execute(
                text("select bonnetje_upsert_user(:issuer, :subject, :email, :email_normalized, :verified, :name)"),
                {
                    "issuer": issuer,
                    "subject": subject,
                    "email": email,
                    "email_normalized": normalize_optional(email),
                    "verified": email is not None and email_verified,
                    "name": name,
                },
            )
        ).scalar_one()
    return await start_session(user_id, previous_token, session_days=session_days)


async def create_first_admin(
    *,
    issuer: str | None = None,
    subject: str | None = None,
    username: str | None = None,
    email: str | None = None,
    email_verified: bool = False,
    name: str | None = None,
    password_hash: str | None = None,
) -> UUID:
    """Create the first user, as an admin, while no user exists, and delete the stored
    setup token.

    :param issuer: The OIDC issuer, for an OIDC or dev admin.
    :param subject: The OIDC subject, with the issuer.
    :param username: The username, for a local admin.
    :param email: The email.
    :param email_verified: Whether the OIDC provider says the email is verified.
    :param name: The display name.
    :param password_hash: The password hash, for a local admin.
    :return: The new user's id.
    :raises ApiError: 409 setup_done when a user exists already.
    """
    try:
        async with system_session() as session:
            return (
                await session.execute(
                    text(
                        "select bonnetje_create_first_admin(:issuer, :subject, :username,"
                        " :username_normalized, :email, :email_normalized, :verified, :name,"
                        " :password_hash)"
                    ),
                    {
                        "issuer": issuer,
                        "subject": subject,
                        "username": username,
                        "username_normalized": normalize_optional(username),
                        "email": email,
                        "email_normalized": normalize_optional(email),
                        "verified": email is not None and email_verified,
                        "name": name,
                        "password_hash": password_hash,
                    },
                )
            ).scalar_one()
    except DBAPIError as exc:
        if raised_code(exc, ["setup_done"]):
            raise ApiError(409, "setup_done", "This instance is already set up") from exc
        raise


async def use_session(token: str, session_days: int | None) -> tuple[UUID, bool] | None:
    """Look up the user of a session token and renew the session when it is used.

    An expired session is deleted and never renewed. A session is renewed to
    session_days from now at most once a day, or once per half of session_days when
    that is shorter: when more than that has passed since it was last extended. The
    renewal is one conditional update, so parallel requests on one session renew it once
    between them.

    :param token: The session token from the cookie.
    :param session_days: How many days a session lasts, or None to not renew.
    :return: The user id and whether this call renewed the session, or None when the
        session is unknown or expired.
    """
    token_hash = hash_token(token)
    now = datetime.now(UTC)
    async with system_session() as session:
        row = (
            await session.execute(
                select(WebSession.user_id, WebSession.expires_at).where(WebSession.token_hash == token_hash)
            )
        ).first()
        if row is None:
            return None
        if row.expires_at <= now:
            await session.execute(delete(WebSession).where(WebSession.token_hash == token_hash))
            return None
        if session_days is None:
            return row.user_id, False
        renewed = await session.execute(
            update(WebSession)
            .where(
                WebSession.token_hash == token_hash,
                WebSession.expires_at > now,
                WebSession.expires_at
                < now + timedelta(days=session_days) - min(RENEW_AFTER, timedelta(days=session_days) / 2),
            )
            .values(expires_at=now + timedelta(days=session_days))
            .returning(WebSession.token_hash)
        )
        return row.user_id, renewed.first() is not None


async def session_user(token: str) -> UUID | None:
    """Look up the user of a session token, without renewing it. An expired session is
    deleted.

    :param token: The session token from the cookie.
    :return: The user id, or None when the session is unknown or expired.
    """
    used = await use_session(token, None)
    return None if used is None else used[0]


async def end_session(token: str) -> None:
    """Delete a session.

    :param token: The session token from the cookie.
    """
    async with system_session() as session:
        await session.execute(delete(WebSession).where(WebSession.token_hash == hash_token(token)))


def normalized_issuer(issuer: str) -> str:
    """Return the issuer as users are stored with it: without a trailing slash.

    :param issuer: The configured issuer URL.
    :return: The issuer.
    """
    return issuer.rstrip("/")


def safe_next(value: str | None) -> str:
    """Return a redirect target that stays on this site.

    Only a path starting with a single slash is kept. Anything a browser could read as
    another host ("//host", "/\\host", control characters) becomes "/".

    :param value: The requested target.
    :return: The target, or "/".
    """
    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)
    ):
        return "/"
    return value


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    """Put a session token into the session cookie of a response.

    :param response: The response.
    :param settings: The configuration; the cookie is Secure outside dev mode.
    :param token: The session token.
    """
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 86400,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.auth_mode != "dev",
    )


async def request_settings(request: Request) -> Settings:
    """Return the settings in force: the app's env settings with the values saved on the
    Admin page that apply.

    :param request: The request.
    :return: The settings.
    """
    return effective(request.app.state.settings, await request.app.state.saved_settings.values())


def _oidc(request: Request) -> StarletteOAuth2App | None:
    return request.app.state.oidc


def _login_response(settings: Settings, target: str, token: str) -> RedirectResponse:
    response = RedirectResponse(target, status_code=302)
    set_session_cookie(response, settings, token)
    return response


def _display_name(userinfo: dict[str, Any], subject: str) -> str:
    for claim in ("name", "preferred_username", "email"):
        value = userinfo.get(claim)
        if isinstance(value, str) and value.strip():
            return value
    return subject


def _disabled() -> ApiError:
    return ApiError(403, "account_disabled", "This account is disabled")


def _email_verified(userinfo: dict[str, Any]) -> bool:
    # Some providers send the claim as the string "true".
    claim = userinfo.get("email_verified")
    return claim is True or (isinstance(claim, str) and claim.lower() == "true")


@router.get("/config")
async def config(request: Request) -> schemas.AuthConfig:
    """Tell the login page which login methods exist and whether setup is needed.

    :param request: The request.
    :return: The login methods ("dev" alone in dev mode), whether anyone may register
        without an invite, and whether the first admin still has to be created.
    """
    settings = await request_settings(request)
    if settings.auth_mode == "dev":
        return schemas.AuthConfig(methods=["dev"], registration_open=False, setup_required=False)
    methods: list[schemas.LoginMethod] = []
    if settings.local_enabled:
        methods.append("local")
    if settings.oidc_enabled:
        methods.append("oidc")
    async with system_session() as session:
        row = (
            await session.execute(
                text(
                    "select bonnetje_needs_setup() as setup,"
                    " (select registration_open from instance_setting) as registration"
                )
            )
        ).one()
    return schemas.AuthConfig(
        methods=methods,
        registration_open=settings.local_enabled and bool(row.registration),
        setup_required=bool(row.setup),
        oidc_name=settings.oidc_display_name,
    )


@router.get("/login")
async def login(request: Request, next_path: Annotated[str | None, Query(alias="next")] = None) -> Response:
    """Start an OIDC login, or in dev mode log in at once and redirect to next.

    :param request: The request.
    :param next_path: Where to go after login; only same-site paths are followed.
    :return: A redirect to the provider, or in dev mode to next.
    :raises ApiError: 404 when neither dev mode nor OIDC is on.
    """
    settings = await request_settings(request)
    target = safe_next(next_path)
    previous = request.cookies.get(SESSION_COOKIE)
    if settings.auth_mode == "dev":
        if await needs_setup():
            user_id = await create_first_admin(issuer=DEV_ISSUER, subject=DEV_SUBJECT, name=DEV_NAME)
            token = await start_session(user_id, previous, session_days=settings.session_days)
        else:
            token = await complete_login(
                DEV_ISSUER,
                DEV_SUBJECT,
                None,
                DEV_NAME,
                session_days=settings.session_days,
                previous_token=previous,
            )
        return _login_response(settings, target, token)
    oidc = _oidc(request)
    if oidc is None:
        raise ApiError(404, "not_found", "Not Found")
    request.session["next"] = target
    redirect_uri = f"{settings.public_url.rstrip('/')}/auth/callback"
    return await oidc.authorize_redirect(request, redirect_uri)


@router.get("/callback")
async def callback(request: Request) -> Response:
    """Finish an OIDC login: create the user on first login and set the session cookie.

    The user is identified only by the claims of the ID token, which Authlib has checked
    (signature, issuer, audience, expiry and nonce). The issuer is stored without a
    trailing slash, so changing only that in the configuration keeps the same users.
    While no user exists, only a login started after POST /auth/setup/oidc goes through,
    and only while the setup token given there is still the current one; it creates the
    first admin.

    :param request: The provider's redirect back to us.
    :return: A redirect to the next path saved at login.
    :raises ApiError: 404 when OIDC is off; 400 login_failed when the provider refused,
        could not be reached, sent no ID token, or the ID token does not check out; 403
        setup_required on an instance without users when the setup token was not given or
        is no longer valid; 403 account_disabled when an admin disabled the user.
    """
    settings = await request_settings(request)
    oidc = _oidc(request)
    if oidc is None:
        raise ApiError(404, "not_found", "Not Found")
    try:
        token = await oidc.authorize_access_token(request)
    except OAuthError as exc:
        raise ApiError(400, "login_failed", f"Login failed: {exc.error}") from exc
    except JoseError as exc:
        # Authlib checks the ID token with joserfc and lets its errors through.
        raise ApiError(400, "login_failed", "Login failed: the ID token is not valid") from exc
    except httpx.HTTPError as exc:
        raise ApiError(400, "login_failed", "Login failed: the login provider could not be reached") from exc
    userinfo = token.get("userinfo")
    if not isinstance(userinfo, dict):
        raise ApiError(400, "login_failed", "Login failed: the provider sent no ID token")
    subject = userinfo.get("sub")
    if not isinstance(subject, str) or not subject:
        raise ApiError(400, "login_failed", "Login failed: the provider sent no subject")
    email = userinfo.get("email")
    issuer = normalized_issuer(str(settings.oidc_issuer))
    email = email if isinstance(email, str) else None
    verified = _email_verified(userinfo)
    name = _display_name(userinfo, subject)
    previous = request.cookies.get(SESSION_COOKIE)
    setup_mark = request.session.pop(SETUP_MARK, None)
    try:
        if await needs_setup():
            if not isinstance(setup_mark, str) or not await setup_hash_matches(settings, setup_mark):
                raise ApiError(403, "setup_required", "Enter the setup token before the first login")
            user_id = await create_first_admin(
                issuer=issuer, subject=subject, email=email, email_verified=verified, name=name
            )
            session_token = await start_session(user_id, previous, session_days=settings.session_days)
        else:
            session_token = await complete_login(
                issuer,
                subject,
                email,
                name,
                session_days=settings.session_days,
                email_verified=verified,
                previous_token=previous,
            )
    except AccountDisabled as exc:
        raise _disabled() from exc
    target = safe_next(request.session.pop("next", None))
    return _login_response(settings, target, session_token)


@router.post("/logout")
async def logout(request: Request, response: Response) -> schemas.LogoutResult:
    """End the session and clear the cookie.

    :param request: The request.
    :param response: The response, to clear the cookie on.
    :return: Where to send the browser: the provider's logout page when the user can log
        in through OIDC and the provider has one, else "/".
    """
    token = request.cookies.get(SESSION_COOKIE)
    user_id = await session_user(token) if token else None
    has_oidc = False
    if user_id is not None:
        async with user_session(user_id) as session:
            issuer = await session.scalar(select(AppUser.oidc_issuer).where(AppUser.id == user_id))
            has_oidc = issuer is not None
    if token:
        await end_session(token)
    request.session.clear()
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=(await request_settings(request)).auth_mode != "dev",
    )
    redirect = "/"
    oidc = _oidc(request)
    if oidc is not None and has_oidc:
        try:
            metadata = await oidc.load_server_metadata()
        except httpx.HTTPError:
            metadata = {}
        redirect = metadata.get("end_session_endpoint") or "/"
    return schemas.LogoutResult(redirect=redirect)
