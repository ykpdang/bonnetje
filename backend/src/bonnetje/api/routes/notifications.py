"""Where and when the user is notified: Apprise URLs, event choices and test messages.

The routes only store choices. The worker sends every message, including a test: asking for
one sets a flag that the worker picks up on its next pass.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.auth import request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError
from bonnetje.config import Settings
from bonnetje.crypto import encrypt
from bonnetje.db.models import NotificationSetting, NotificationTarget
from bonnetje.notify.guard import UrlRefused, check_url, is_admin, private_allowed
from bonnetje.notify.sender import load_target
from bonnetje.notify.service import ensure_setting

router = APIRouter()


def _target(row: NotificationTarget) -> schemas.NotificationTarget:
    return schemas.NotificationTarget(
        id=row.id,
        kind=row.kind,
        created_at=row.created_at,
        test_pending=row.test_requested_at is not None,
        tested_at=row.tested_at,
        test_ok=row.test_ok,
    )


def _choices(row: NotificationSetting) -> schemas.NotificationSettings:
    return schemas.NotificationSettings(
        notify_relink=row.notify_relink,
        notify_sync_failing=row.notify_sync_failing,
        weekly_enabled=row.weekly_enabled,
        monthly_enabled=row.monthly_enabled,
        weekly_weekday=row.weekly_weekday,
        summary_hour=row.summary_hour,
    )


async def _view(session: AsyncSession, user_id: UUID, settings: Settings) -> schemas.Notifications:
    row = await ensure_setting(session, user_id)
    targets = await session.scalars(
        select(NotificationTarget).order_by(NotificationTarget.created_at, NotificationTarget.id)
    )
    return schemas.Notifications(
        enabled=settings.notifications_enabled,
        targets=[_target(target) for target in targets],
        settings=_choices(row),
    )


async def _owned_target(
    session: AsyncSession, user_id: UUID, target_id: UUID
) -> NotificationTarget:
    target = await session.get(NotificationTarget, target_id)
    if target is None or target.user_id != user_id:
        raise ApiError(404, "not_found", "Notification target not found")
    return target


@router.get("/notifications")
async def get_notifications(
    request: Request, user_id: CurrentUser, session: Db
) -> schemas.Notifications:
    """Return the user's notification targets and settings.

    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The targets, without their URLs, and the settings; enabled says whether the
        instance sends notifications at all.
    """
    return await _view(session, user_id, await request_settings(request))


@router.put("/notifications/settings")
async def put_notification_settings(
    body: schemas.NotificationSettings,
    request: Request,
    user_id: CurrentUser,
    session: Db,
) -> schemas.Notifications:
    """Replace the user's notification settings.

    A new weekday or hour applies from the next scheduled moment. The worker never sends a
    summary for a week or month it already sent one for, so a new time does not repeat one.

    :param body: The settings.
    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The targets and settings as stored.
    """
    row = await ensure_setting(session, user_id)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    await session.flush()
    return await _view(session, user_id, await request_settings(request))


@router.post("/notifications/targets", status_code=201)
async def add_notification_target(
    body: schemas.NotificationTargetCreate, request: Request, user_id: CurrentUser, session: Db
) -> schemas.NotificationTarget:
    """Add an Apprise URL. It is stored encrypted and never sent back.

    :param body: The URL, like ntfy://my-topic or tgram://bot-token/chat-id.
    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The new target, shown by its kind only.
    :raises ApiError: 422 scheme_not_allowed for a service that is not on the allowlist;
        422 private_address for a host that is or resolves to a private or internal
        address, and 422 unresolvable_host for one that does not resolve (both lifted for
        admins and when the instance allows private addresses); 422 invalid_url when Apprise
        does not understand the URL (no message repeats it); 422 one_url_per_target when the
        text holds several URLs (separated by spaces or commas); scheme_not_allowed also
        covers a service Apprise loads that is not on the allowlist; 409 too_many_targets when the
        user has BONNETJE_NOTIFICATIONS_MAX_TARGETS URLs already (no limit for admins or
        when the setting is 0).
    """
    settings = await request_settings(request)
    allow_private = await private_allowed(session, user_id, settings)
    try:
        # Loading comes first: the early host check reads only the start of the text, which is
        # meaningless when it holds several URLs. A URL Apprise does not understand still gets
        # the more specific answer of the early check.
        try:
            kind = await load_target(body.url)
        except UrlRefused as refused:
            if refused.code == "invalid_url":
                await check_url(body.url, allow_private)
            raise
        await check_url(body.url, allow_private)
    except UrlRefused as refused:
        raise ApiError(422, refused.code, refused.message) from None
    await ensure_setting(session, user_id)
    # Adds of the same user wait for each other here, so they cannot pass the limit together.
    await session.execute(
        select(NotificationSetting.user_id)
        .where(NotificationSetting.user_id == user_id)
        .with_for_update()
    )
    limit = settings.notifications_max_targets
    if limit > 0 and not await is_admin(session, user_id):
        count = await session.scalar(select(func.count()).select_from(NotificationTarget))
        if (count or 0) >= limit:
            raise ApiError(409, "too_many_targets", f"At most {limit} notification URLs")
    row = NotificationTarget(user_id=user_id, url_enc=encrypt(body.url), kind=kind)
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return _target(row)


@router.delete("/notifications/targets/{target_id}", status_code=204)
async def delete_notification_target(
    target_id: UUID, user_id: CurrentUser, session: Db
) -> Response:
    """Remove an Apprise URL.

    :param target_id: The target.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty response.
    :raises ApiError: 404 not_found when the user has no such target.
    """
    await _owned_target(session, user_id, target_id)
    await session.execute(delete(NotificationTarget).where(NotificationTarget.id == target_id))
    return Response(status_code=204)


@router.post("/notifications/targets/{target_id}/test", status_code=202)
async def test_notification_target(
    target_id: UUID, request: Request, user_id: CurrentUser, session: Db
) -> schemas.NotificationTarget:
    """Ask the worker to send a test message to one URL.

    The worker sends it on its next pass, within about half a minute. Poll GET
    /notifications: test_pending turns false and test_ok tells whether the message went out.

    :param target_id: The target.
    :param request: The request.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The target, with test_pending set.
    :raises ApiError: 404 not_found when the user has no such target; 409
        notifications_disabled when the instance has notifications switched off.
    """
    if not (await request_settings(request)).notifications_enabled:
        raise ApiError(409, "notifications_disabled", "Notifications are switched off here")
    target = await _owned_target(session, user_id, target_id)
    target.test_requested_at = datetime.now(UTC)
    await session.flush()
    return _target(target)
