"""Households, their members and single-use invite links."""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje import throttle
from bonnetje.api import schemas
from bonnetje.api.auth import hash_token, request_settings
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.api.errors import ApiError
from bonnetje.api.local_auth import client_address_key
from bonnetje.db.models import AppUser, Household, HouseholdInvite, HouseholdMember

router = APIRouter()

INVITE_DAYS = 7


async def _view(session: AsyncSession, household: Household) -> schemas.Household:
    rows = await session.execute(
        select(HouseholdMember, AppUser.display_name)
        .join(AppUser, AppUser.id == HouseholdMember.user_id)
        .where(HouseholdMember.household_id == household.id)
        .order_by(HouseholdMember.joined_at, HouseholdMember.user_id)
    )
    return schemas.Household(
        id=household.id,
        name=household.name,
        members=[
            schemas.HouseholdMember(
                user_id=member.user_id,
                display_name=display_name or "",
                role=member.role,  # pyrefly: ignore[bad-argument-type]
                joined_at=member.joined_at,
            )
            for member, display_name in rows
        ],
    )


async def _membership(
    session: AsyncSession, user_id: UUID, household_id: UUID
) -> tuple[Household, HouseholdMember]:
    """Return the household and the caller's own membership, or 404 when not a member."""
    row = (
        await session.execute(
            select(Household, HouseholdMember)
            .join(HouseholdMember, HouseholdMember.household_id == Household.id)
            .where(Household.id == household_id, HouseholdMember.user_id == user_id)
        )
    ).first()
    if row is None:
        raise ApiError(404, "not_found", "Household not found")
    return row[0], row[1]


async def _owned(session: AsyncSession, user_id: UUID, household_id: UUID) -> Household:
    household, membership = await _membership(session, user_id, household_id)
    if membership.role != "owner":
        raise ApiError(403, "not_owner", "Only an owner can do this")
    return household


async def _lock_owners(session: AsyncSession, household_id: UUID) -> list[UUID]:
    """Return the owners' ids, locking their rows so two changes cannot both drop the last."""
    return list(
        await session.scalars(
            select(HouseholdMember.user_id)
            .where(HouseholdMember.household_id == household_id, HouseholdMember.role == "owner")
            .with_for_update()
        )
    )


@router.post("/households", status_code=201)
async def create_household(
    body: schemas.HouseholdCreate, user_id: CurrentUser, session: Db
) -> schemas.Household:
    """Create a household with the caller as its owner.

    :param body: The name.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The household.
    """
    household = Household(name=body.name, created_by=user_id)
    session.add(household)
    await session.flush()
    # Core insert without RETURNING: the new row is not yet visible to the read policy,
    # which would reject a returned row.
    await session.execute(
        insert(HouseholdMember).values(household_id=household.id, user_id=user_id, role="owner")
    )
    return await _view(session, household)


@router.get("/households/{household_id}")
async def get_household(household_id: UUID, user_id: CurrentUser, session: Db) -> schemas.Household:
    """Return a household the caller is in.

    :param household_id: The household.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The household and its members.
    :raises ApiError: 404 not_found when the caller is not a member.
    """
    household, _ = await _membership(session, user_id, household_id)
    return await _view(session, household)


@router.patch("/households/{household_id}")
async def rename_household(
    household_id: UUID, body: schemas.HouseholdUpdate, user_id: CurrentUser, session: Db
) -> schemas.Household:
    """Rename a household.

    :param household_id: The household.
    :param body: The new name.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The household.
    :raises ApiError: 404 not_found when the caller is not a member; 403 not_owner when
        the caller is not an owner.
    """
    household = await _owned(session, user_id, household_id)
    household.name = body.name
    await session.flush()
    return await _view(session, household)


@router.delete("/households/{household_id}", status_code=204)
async def delete_household(household_id: UUID, user_id: CurrentUser, session: Db) -> Response:
    """Delete a household with its members and invites.

    :param household_id: The household.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response.
    :raises ApiError: 404 not_found when the caller is not a member; 403 not_owner when
        the caller is not an owner.
    """
    household = await _owned(session, user_id, household_id)
    await session.delete(household)
    await session.flush()
    return Response(status_code=204)


@router.post("/households/{household_id}/invites", status_code=201)
async def create_invite(
    household_id: UUID, request: Request, user_id: CurrentUser, session: Db
) -> schemas.Invite:
    """Create a single-use invite link, valid for 7 days. Only its hash is stored.

    :param household_id: The household.
    :param request: The request, for the public URL.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The link and when it expires.
    :raises ApiError: 404 not_found when the caller is not a member; 403 not_owner when
        the caller is not an owner.
    """
    await _owned(session, user_id, household_id)
    settings = await request_settings(request)
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=INVITE_DAYS)
    session.add(
        HouseholdInvite(
            token_hash=hash_token(token),
            household_id=household_id,
            created_by=user_id,
            expires_at=expires_at,
        )
    )
    await session.flush()
    return schemas.Invite(
        url=f"{settings.public_url.rstrip('/')}/invite/{token}", expires_at=expires_at
    )


@router.get("/invites/{token}")
async def preview_invite(token: str, request: Request, session: Db) -> schemas.InvitePreview:
    """Show which household an invite link joins and who made it, without using it.

    Requests are counted per client address, and slowed down past the free attempts like
    the other token checks.

    :param token: The token from the invite URL.
    :param request: The request, for the client address.
    :param session: A session for the logged-in user.
    :return: The household's name and the inviter's display name.
    :raises ApiError: 404 not_found when the token is unknown; 410 invite_invalid when the
        invite is used or expired.
    """
    await throttle.slow_down(client_address_key(request))
    row = (
        await session.execute(
            text("select state, household_name, inviter_name from bonnetje_preview_invite(:hash)"),
            {"hash": hash_token(token)},
        )
    ).first()
    if row is None:
        raise ApiError(404, "not_found", "Invite not found")
    if row.state != "valid":
        raise ApiError(410, "invite_invalid", "This invite is invalid or has expired")
    return schemas.InvitePreview(household_name=row.household_name, inviter_name=row.inviter_name)


@router.post("/invites/{token}/accept")
async def accept_invite(
    token: str, body: schemas.InviteAccept, user_id: CurrentUser, session: Db
) -> schemas.Household:
    """Join the household an invite link belongs to.

    :param token: The token from the invite URL.
    :param body: The confirmation; a request without it is refused with 422.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The household.
    :raises ApiError: 410 invite_invalid when the token is unknown, used or expired.
    """
    try:
        household_id = await session.scalar(select(func.bonnetje_accept_invite(hash_token(token))))
    except DBAPIError as exc:
        if "invite_invalid" in str(exc.orig):
            raise ApiError(410, "invite_invalid", "This invite is invalid or has expired") from exc
        raise
    household, _ = await _membership(session, user_id, household_id)
    return await _view(session, household)


@router.patch("/households/{household_id}/members/{member_id}")
async def update_member(
    household_id: UUID,
    member_id: UUID,
    body: schemas.MemberUpdate,
    user_id: CurrentUser,
    session: Db,
) -> schemas.Household:
    """Change a member's role.

    :param household_id: The household.
    :param member_id: The member.
    :param body: The new role.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The household.
    :raises ApiError: 404 not_found when the caller is not a member of the household or
        the member is not in it; 403 not_owner when the caller is not an owner; 409
        last_owner when this would leave no owner.
    """
    household = await _owned(session, user_id, household_id)
    member = await session.get(HouseholdMember, (household_id, member_id))
    if member is None:
        raise ApiError(404, "not_found", "Member not found")
    if member.role == "owner" and body.role != "owner":
        if await _lock_owners(session, household_id) == [member_id]:
            raise ApiError(409, "last_owner", "A household needs at least one owner")
    if member.role != body.role:
        member.role = body.role
        await session.flush()
    return await _view(session, household)


@router.delete("/households/{household_id}/members/{member_id}", status_code=204)
async def remove_member(
    household_id: UUID, member_id: UUID, user_id: CurrentUser, session: Db
) -> Response:
    """Remove a member. An owner may remove anyone; a member may remove only themselves.

    :param household_id: The household.
    :param member_id: The member to remove.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response.
    :raises ApiError: 404 not_found when the caller is not a member of the household or
        the member is not in it; 403 not_owner when a member removes someone else; 409
        last_owner when the removed member is the only owner.
    """
    _, mine = await _membership(session, user_id, household_id)
    if member_id != user_id and mine.role != "owner":
        raise ApiError(403, "not_owner", "Only an owner can remove other members")
    member = await session.get(HouseholdMember, (household_id, member_id))
    if member is None:
        raise ApiError(404, "not_found", "Member not found")
    if member.role == "owner" and await _lock_owners(session, household_id) == [member_id]:
        raise ApiError(
            409,
            "last_owner",
            "The last owner cannot leave. Delete the household or make someone else an owner.",
        )
    await session.delete(member)
    await session.flush()
    return Response(status_code=204)
