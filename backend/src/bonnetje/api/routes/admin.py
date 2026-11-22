"""Admin API under /api/admin: users, invites, instance settings, app settings and sync health.

Every route needs an enabled admin (403 admin_required otherwise). All reads and changes go
through the bonnetje_admin_* database functions, which check the same and return account
metadata only. Row-level security still applies to the admin's own session, so nothing
here can read another user's receipts or amounts.

The instance settings are the registration switch. The app settings are the values in
app_settings.EDITABLE that an admin saves on the Admin page; an env variable that is set
locks its setting.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.auth import hash_token, request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError, raised_code
from bonnetje.api.local_auth import name_taken
from bonnetje.app_settings import EDITABLE, effective, env_name, limits, locked_names, read_saved
from bonnetje.config import Settings
from bonnetje.login_names import normalize_name, normalize_optional

PASSWORD_LINK_DAYS = 3
SYNC_ERROR_ROWS = 20

# Exceptions the admin functions raise: (status, code, message).
ERRORS: dict[str, tuple[int, str, str]] = {
    "admin_required": (403, "admin_required", "Only admins can do this"),
    "user_not_found": (404, "not_found", "User not found"),
    "cannot_change_self": (409, "cannot_change_self", "Admins cannot do this to themselves"),
    "not_local": (409, "not_local", "This user has no local account"),
    "not_oidc": (409, "not_oidc", "That user does not log in through OIDC only"),
    "email_mismatch": (409, "email_mismatch", "The two accounts do not have the same email"),
    "email_unverified": (
        409,
        "email_unverified",
        "The OIDC provider has not verified that account's email",
    ),
    "oidc_user_disabled": (409, "oidc_user_disabled", "That OIDC account is disabled"),
    "confirm_mismatch": (
        400,
        "confirm_mismatch",
        "Type the local username and the OIDC account's email to confirm",
    ),
    "oidc_user_has_data": (
        409,
        "oidc_user_has_data",
        "The OIDC account already has data; only an unused account can be linked",
    ),
}


async def require_admin(session: Db) -> None:
    """Refuse anyone but an enabled admin.

    :param session: A session for the logged-in user.
    :raises ApiError: 403 admin_required.
    """
    if not await session.scalar(text("select bonnetje_is_admin()")):
        raise ApiError(*ERRORS["admin_required"])


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


async def _call(session: AsyncSession, sql: str, params: dict[str, Any]) -> Any:
    """Run an admin function and turn its known exceptions into API errors.

    :param session: The admin's session.
    :param sql: The statement.
    :param params: Its parameters.
    :return: The result.
    :raises ApiError: As listed in ERRORS, or 409 name_taken.
    """
    try:
        return await session.execute(text(sql), params)
    except IntegrityError as exc:
        if (error := name_taken(exc)) is not None:
            raise error from exc
        raise
    except DBAPIError as exc:
        code = raised_code(exc, ERRORS)
        if code is not None:
            raise ApiError(*ERRORS[code]) from exc
        raise


def _user(row: Any) -> schemas.AdminUser:
    methods: list[Any] = [
        method for method, on in (("local", row.has_password), ("oidc", row.has_oidc)) if on
    ]
    return schemas.AdminUser(
        id=row.id,
        name=row.name,
        username=row.username,
        email=row.email,
        created_at=row.created_at,
        last_login_at=row.last_login_at,
        is_admin=row.is_admin,
        disabled=row.disabled,
        auth_methods=methods,
        ah_status=row.ah_status,
        ah_last_sync_at=row.ah_last_sync_at,
        ah_last_sync_error=row.ah_last_sync_error,
        last_job_state=row.job_state,
        last_job_error=row.job_error,
        last_job_at=row.job_at,
    )


async def _one_user(session: AsyncSession, user_id: UUID) -> schemas.AdminUser:
    row = (
        await _call(session, "select * from bonnetje_admin_users() where id = :id", {"id": user_id})
    ).first()
    if row is None:
        raise ApiError(*ERRORS["user_not_found"])
    return _user(row)


async def _local_settings(request: Request) -> Settings:
    settings = await request_settings(request)
    if not settings.local_enabled:
        raise ApiError(409, "local_disabled", "Local accounts are turned off")
    return settings


async def _new_link(
    session: AsyncSession,
    settings: Settings,
    kind: str,
    user_id: UUID | None,
    days: int,
) -> schemas.Link:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=days)
    await _call(
        session,
        "select bonnetje_admin_create_token(:kind, :user, :hash, :expires)",
        {"kind": kind, "user": user_id, "hash": hash_token(token), "expires": expires_at},
    )
    page = "register" if kind == "invite" else "reset-password"
    return schemas.Link(
        url=f"{settings.public_url.rstrip('/')}/{page}/{token}", expires_at=expires_at
    )


@router.get("/users")
async def list_users(session: Db) -> list[schemas.AdminUser]:
    """List every user with account and sync metadata, oldest first.

    :param session: The admin's session.
    :return: The users.
    """
    return [_user(row) for row in await _call(session, "select * from bonnetje_admin_users()", {})]


@router.post("/users", status_code=201)
async def create_user(
    body: schemas.AdminUserCreate, request: Request, session: Db
) -> schemas.AdminUserCreated:
    """Create a local account without a password, and a link for its owner to set one.

    An email entered here counts as verified.

    :param body: The username, email, display name and admin flag.
    :param request: The request.
    :param session: The admin's session.
    :return: The user and the single-use link, valid for 3 days.
    :raises ApiError: 409 name_taken; 409 local_disabled when local accounts are off.
    """
    settings = await _local_settings(request)
    user_id = (
        await _call(
            session,
            "select bonnetje_admin_create_user("
            ":username, :username_normalized, :email, :email_normalized, :name, :admin)",
            {
                "username": body.username,
                "username_normalized": normalize_name(body.username),
                "email": body.email,
                "email_normalized": normalize_optional(body.email),
                "name": body.display_name or body.username,
                "admin": body.is_admin,
            },
        )
    ).scalar_one()
    link = await _new_link(session, settings, "reset", user_id, PASSWORD_LINK_DAYS)
    return schemas.AdminUserCreated(user=await _one_user(session, user_id), password_link=link)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: UUID, body: schemas.AdminUserUpdate, session: Db
) -> schemas.AdminUser:
    """Disable or enable a user, or make them an admin or not. Disabling ends their sessions.

    Disabling a user, or taking away their admin rights, also deletes the unused invite and
    password links they made. Changes to admins happen one at a time, and the caller must
    still be an admin when their turn comes, so two admins cannot remove each other.

    :param user_id: The user.
    :param body: The fields to change; left-out fields stay as they are.
    :param session: The admin's session.
    :return: The user.
    :raises ApiError: 404 not_found; 409 cannot_change_self for the admin's own account.
    """
    await _call(
        session,
        "select bonnetje_admin_update_user(:id, :disabled, :admin)",
        {"id": user_id, "disabled": body.disabled, "admin": body.is_admin},
    )
    return await _one_user(session, user_id)


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(
    user_id: UUID, confirm: Annotated[str, Query(max_length=300)], session: Db
) -> Response:
    """Delete a user and everything they own: receipts, AH link, groups, budgets, sessions.

    Households they were in keep their other members; one left without members is deleted.

    :param user_id: The user.
    :param confirm: Must equal the user's name as the user list shows it.
    :param session: The admin's session.
    :return: 204.
    :raises ApiError: 404 not_found; 400 confirm_mismatch; 409 cannot_change_self.
    """
    user = await _one_user(session, user_id)
    if confirm != user.name:
        raise ApiError(400, "confirm_mismatch", "Type the user's name to confirm")
    await _call(session, "select bonnetje_admin_delete_user(:id)", {"id": user_id})
    return Response(status_code=204)


@router.post("/users/{user_id}/password-reset", status_code=201)
async def reset_password(user_id: UUID, request: Request, session: Db) -> schemas.Link:
    """Make a single-use link that sets a new password, valid for 3 days.

    Older unused reset links of the user stop working. The current password keeps working
    until the link is used.

    :param user_id: The user.
    :param request: The request.
    :param session: The admin's session.
    :return: The link.
    :raises ApiError: 404 not_found; 409 not_local for a user without a username; 409
        local_disabled when local accounts are off.
    """
    settings = await _local_settings(request)
    return await _new_link(session, settings, "reset", user_id, PASSWORD_LINK_DAYS)


@router.post("/users/{user_id}/link-oidc")
async def link_oidc(user_id: UUID, body: schemas.AdminLinkOidc, session: Db) -> schemas.AdminUser:
    """Attach the OIDC identity of an unused OIDC-only account to a local account.

    The OIDC account must be enabled, and its provider must have verified its email, which
    must be the local account's email. Equal emails are not proof that one person owns
    both accounts, so the admin confirms by typing the local username and that email.
    Nothing is ever linked without this call. The OIDC account is deleted, and its owner
    logs in to the local account from then on, with either method.

    :param user_id: The local account.
    :param body: The OIDC account and the confirmation.
    :param session: The admin's session.
    :return: The local account.
    :raises ApiError: 409 not_local, not_oidc, oidc_user_disabled, email_unverified,
        email_mismatch or oidc_user_has_data; 400 confirm_mismatch.
    """
    await _call(
        session,
        "select bonnetje_admin_link_oidc(:local, :oidc, :username, :email)",
        {
            "local": user_id,
            "oidc": body.oidc_user_id,
            "username": normalize_name(body.confirm_username),
            "email": normalize_name(body.confirm_email),
        },
    )
    return await _one_user(session, user_id)


@router.post("/invites", status_code=201)
async def create_invite(body: schemas.InviteCreate, request: Request, session: Db) -> schemas.Link:
    """Make a single-use link to register a local account.

    :param body: How many days the link works (1 to 30, default 7).
    :param request: The request.
    :param session: The admin's session.
    :return: The link.
    :raises ApiError: 409 local_disabled when local accounts are off.
    """
    settings = await _local_settings(request)
    return await _new_link(session, settings, "invite", None, body.days)


async def _settings_view(session: AsyncSession) -> schemas.InstanceSettings:
    registration = await session.scalar(text("select registration_open from instance_setting"))
    return schemas.InstanceSettings(registration_open=bool(registration))


@router.get("/settings")
async def get_settings(session: Db) -> schemas.InstanceSettings:
    """Return the instance settings.

    :param session: The admin's session.
    :return: The settings.
    """
    return await _settings_view(session)


@router.patch("/settings")
async def update_settings(
    body: schemas.InstanceSettingsUpdate, session: Db
) -> schemas.InstanceSettings:
    """Open or close registration without an invite.

    :param body: The new settings.
    :param session: The admin's session.
    :return: The settings.
    """
    await _call(
        session, "select bonnetje_admin_set_registration(:open)", {"open": body.registration_open}
    )
    return await _settings_view(session)


def _app_settings_view(base: Settings, saved: dict[str, bool | int]) -> schemas.AppSettings:
    locked = locked_names(base)
    in_force = effective(base, saved)
    rows = []
    for name in EDITABLE:
        low, high = limits(name)
        rows.append(
            schemas.AppSetting(
                name=name,
                env=env_name(name),
                value=getattr(in_force, name),
                saved=saved.get(name),
                default=Settings.model_fields[name].default,
                locked=name in locked,
                min=low,
                max=high,
            )
        )
    return schemas.AppSettings(settings=rows)


@router.get("/app-settings")
async def get_app_settings(request: Request, session: Db) -> schemas.AppSettings:
    """Return the settings an admin can save, with the value in force for each.

    :param request: The request.
    :param session: The admin's session.
    :return: The settings in the order of app_settings.EDITABLE. The saved values are read
        fresh from the database.
    """
    return _app_settings_view(request.app.state.settings, await read_saved(session))


@router.patch("/app-settings")
async def update_app_settings(
    body: schemas.AppSettingsUpdate, request: Request, session: Db, user: CurrentUser
) -> schemas.AppSettings:
    """Save, or clear, some of the app settings.

    A value saves that setting, null clears it back to the default, and a left-out setting
    stays as it is. This api process uses the new values at once; the worker and other api
    processes pick them up within about a minute.

    :param body: The values to save.
    :param request: The request.
    :param session: The admin's session.
    :param user: The admin.
    :return: The settings, as GET gives them.
    :raises ApiError: 409 setting_locked for a setting whose env variable is set; 409
        local_needs_oidc when turning local accounts off while OIDC login is not enabled;
        409 admin_needs_oidc when turning local accounts off while the admin has no OIDC
        login.
    """
    base: Settings = request.app.state.settings
    sent = body.model_fields_set
    if locked := sorted(sent & locked_names(base), key=EDITABLE.index):
        names = ", ".join(env_name(name) for name in locked)
        raise ApiError(409, "setting_locked", f"Set by the environment variable {names}")
    if body.auth_local is False:
        if not base.oidc_enabled:
            raise ApiError(
                409, "local_needs_oidc", "Local accounts can only be turned off when OIDC is set up"
            )
        row = (
            await _call(
                session, "select has_oidc from bonnetje_admin_users() where id = :id", {"id": user}
            )
        ).first()
        if row is None or not row.has_oidc:
            raise ApiError(
                409, "admin_needs_oidc", "Log in through OIDC with your own account to do this"
            )
    saved = await read_saved(session)
    for name in sent:
        if (value := getattr(body, name)) is None:
            saved.pop(name, None)
        else:
            saved[name] = value
    await _call(
        session,
        "select bonnetje_admin_set_app_settings("
        + ", ".join(f":{name}" for name in EDITABLE)
        + ")",
        {name: saved.get(name) for name in EDITABLE},
    )
    request.app.state.saved_settings.forget()
    return _app_settings_view(base, saved)


@router.get("/health")
async def health(session: Db) -> schemas.AdminHealth:
    """Show unparsed AH data per format and how the syncs are doing.

    :param session: The admin's session.
    :return: Open unparsed items per kind and format with the latest error, and sync counts
        with the latest failed jobs.
    """
    formats = await _call(session, "select * from bonnetje_admin_format_health()", {})
    sync = (await _call(session, "select * from bonnetje_admin_sync_health()", {})).one()
    errors = await _call(
        session, "select * from bonnetje_admin_sync_errors(:rows)", {"rows": SYNC_ERROR_ROWS}
    )
    return schemas.AdminHealth(
        formats=[
            schemas.FormatHealth(
                kind=row.kind,
                ah_format=row.ah_format,
                open=row.open_count,
                last_seen=row.last_seen,
                last_error=row.last_error,
            )
            for row in formats
        ],
        sync=schemas.SyncHealth(
            linked_accounts=sync.linked,
            needs_relink=sync.needs_relink,
            queued=sync.queued,
            running=sync.running,
            failed_last_week=sync.failed_last_week,
            recent_errors=[
                schemas.SyncError(user_id=row.user_id, at=row.at, error=row.error) for row in errors
            ],
        ),
    )
