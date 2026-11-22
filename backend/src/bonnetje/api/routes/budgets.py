"""Monthly budgets per scope, and a month's spending against them.

The "me" scope has the caller's personal budgets; a household scope has the household's,
shared by its members and changed only by its owners. A budget's category is an AH top-level
category ("ah:<id>"), which counts every line in it whatever the viewer's groups (but with
the viewer's own category overrides, so two members can see different spending against the
same household budget), or one of the caller's own groups ("group:<uuid>"), which only a
personal budget can use.
"""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import BigInteger, ColumnElement, Date, cast, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Scope
from bonnetje.db.models import Budget, CategoryGroup, HouseholdMember, Receipt, Taxonomy
from bonnetje.insights.pace import MAX_HISTORY_MONTHS, month_pace, project
from bonnetje.lines import counted, load_lines
from bonnetje.periods import AMSTERDAM, Period, amsterdam_range, period_for, previous_periods

router = APIRouter()


def _household_of(scope: str) -> UUID | None:
    """Return the household id of a scope that resolve_scope accepted, None for "me"."""
    return None if scope == "me" else UUID(scope.partition(":")[2])


def _owned_by(user_id: UUID, household_id: UUID | None) -> ColumnElement[bool]:
    """Return the condition that picks the budgets of a scope."""
    if household_id is None:
        return (Budget.user_id == user_id) & Budget.household_id.is_(None)
    return Budget.household_id == household_id


async def _can_edit(session: AsyncSession, user_id: UUID, household_id: UUID | None) -> bool:
    if household_id is None:
        return True
    role = await session.scalar(
        select(HouseholdMember.role).where(
            HouseholdMember.household_id == household_id, HouseholdMember.user_id == user_id
        )
    )
    return role == "owner"


async def _category_names(session: AsyncSession, keys: list[str]) -> dict[str, str]:
    """Return the names of budget categories that still exist, by key."""
    ah_ids = [int(key[3:]) for key in keys if key.startswith("ah:")]
    group_ids = [UUID(key[6:]) for key in keys if key.startswith("group:")]
    names: dict[str, str] = {}
    if ah_ids:
        rows = await session.execute(
            select(Taxonomy.id, Taxonomy.name).where(Taxonomy.id.in_(ah_ids))
        )
        names.update({f"ah:{node_id}": name for node_id, name in rows})
    if group_ids:
        rows = await session.execute(
            select(CategoryGroup.id, CategoryGroup.name).where(CategoryGroup.id.in_(group_ids))
        )
        names.update({f"group:{group_id}": name for group_id, name in rows})
    return names


async def _load(session: AsyncSession, user_id: UUID, household_id: UUID | None) -> list[Budget]:
    return list(
        await session.scalars(
            select(Budget).where(_owned_by(user_id, household_id)).order_by(Budget.id)
        )
    )


async def _view(session: AsyncSession, user_id: UUID, household_id: UUID | None) -> schemas.Budgets:
    rows = await _load(session, user_id, household_id)
    keys = [row.category_key for row in rows if row.category_key is not None]
    names = await _category_names(session, keys)
    return schemas.Budgets(
        can_edit=await _can_edit(session, user_id, household_id),
        total_cents=next((row.amount_cents for row in rows if row.category_key is None), None),
        categories=[
            schemas.BudgetCategory(key=key, name=names.get(key), amount_cents=row.amount_cents)
            for row in rows
            if (key := row.category_key) is not None
        ],
    )


@router.get("/budgets")
async def get_budgets(user_id: CurrentUser, session: Db, scope: Scope) -> schemas.Budgets:
    """Return a scope's monthly budgets.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The budgets, and whether the caller may change them.
    :raises ApiError: 404 not_found for a household the user is not in.
    """
    await resolve_scope(scope, user_id, session)
    return await _view(session, user_id, _household_of(scope))


async def _check_keys(
    session: AsyncSession, user_id: UUID, household_id: UUID | None, keys: list[str]
) -> None:
    """Refuse budget categories that are no top-level category or own group.

    :param keys: Normalized budget keys.
    :raises ApiError: 422 invalid_request, with the refused keys in "keys", for an AH key that is
        no top-level category, a group key on a household, or a group that is not the caller's.
    """
    ah_ids = {int(key[3:]) for key in keys if key.startswith("ah:")}
    group_ids = {UUID(key[6:]) for key in keys if key.startswith("group:")}
    known: set[str] = set()
    if ah_ids:
        tops = await session.scalars(
            select(Taxonomy.id).where(Taxonomy.id.in_(ah_ids), Taxonomy.parent_id.is_(None))
        )
        known.update(f"ah:{found}" for found in tops)
    if group_ids and household_id is None:
        own = await session.scalars(
            select(CategoryGroup.id).where(
                CategoryGroup.id.in_(group_ids), CategoryGroup.user_id == user_id
            )
        )
        known.update(f"group:{found}" for found in own)
    unknown = [key for key in keys if key not in known]
    if unknown:
        raise ApiError(
            422,
            "invalid_request",
            "A budget needs a top-level AH category or one of your own groups",
            {"keys": unknown},
        )


@router.put("/budgets")
async def put_budgets(
    body: schemas.BudgetsUpdate, user_id: CurrentUser, session: Db, scope: Scope
) -> schemas.Budgets:
    """Replace a scope's monthly budgets.

    :param body: The total, or None for no total, and the per-category budgets.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :return: The budgets as stored.
    :raises ApiError: 404 not_found for a household the user is not in; 403 not_owner when a
        household member who is no owner tries; 422 invalid_request for an unknown category.
    """
    await resolve_scope(scope, user_id, session)
    household_id = _household_of(scope)
    if not await _can_edit(session, user_id, household_id):
        raise ApiError(403, "not_owner", "Only an owner can change the household's budgets")
    keys = [schemas.normalize_budget_key(category.key) for category in body.categories]
    await _check_keys(session, user_id, household_id, keys)
    await session.execute(delete(Budget).where(_owned_by(user_id, household_id)))
    owner_id = None if household_id else user_id
    amounts: list[tuple[str | None, int]] = [
        (key, category.amount_cents) for key, category in zip(keys, body.categories, strict=True)
    ]
    if body.total_cents is not None:
        amounts.insert(0, (None, body.total_cents))
    for key, cents in amounts:
        session.add(
            Budget(
                user_id=owner_id, household_id=household_id, category_key=key, amount_cents=cents
            )
        )
    await session.flush()
    return await _view(session, user_id, household_id)


async def _daily_totals(
    session: AsyncSession, user_ids: list[UUID], start: date, end: date
) -> dict[date, int]:
    """Return the receipt totals per Amsterdam day, for days with receipts."""
    lower, upper = amsterdam_range(start, end)
    day = cast(func.timezone("Europe/Amsterdam", Receipt.purchased_at), Date())
    rows = await session.execute(
        select(day, cast(func.sum(Receipt.total_cents), BigInteger()))
        .where(
            Receipt.user_id.in_(user_ids),
            Receipt.purchased_at >= lower,
            Receipt.purchased_at < upper,
            counted(),
        )
        .group_by(day)
    )
    return {found: total for found, total in rows}


def _category_spent(lines: list[schemas.Line], key: str) -> int:
    """Return the net spend of a budget category: an AH top level or the viewer's group."""
    if key.startswith("ah:"):
        top = int(key[3:])
        return sum(
            line.net_cents
            for line in lines
            if line.category_path and line.category_path[0].id == top
        )
    return sum(line.net_cents for line in lines if line.group.key == key)


@router.get("/budgets/pace")
async def budget_pace(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    day: Annotated[str, Query(alias="date", pattern=DATE_PATTERN)],
) -> schemas.BudgetPace:
    """Return a month's spending against the scope's budgets, with a projection.

    :param user_id: The logged-in user; their groups and overrides apply to group budgets.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param day: Any day in the month, YYYY-MM-DD.
    :return: The month's pace.
    :raises ApiError: 422 invalid_request when the day does not exist or is out of range;
        404 not_found for a household the user is not in.
    """
    try:
        month = period_for("month", date.fromisoformat(day))
        history_start = previous_periods(month, MAX_HISTORY_MONTHS)[-1].start
        amsterdam_range(history_start, month.end)
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_request", "date must be a real date in range") from None
    user_ids = await resolve_scope(scope, user_id, session)
    today = datetime.now(AMSTERDAM).date()
    return await compute_pace(session, user_id, user_ids, _household_of(scope), month, today)


async def compute_pace(
    session: AsyncSession,
    user_id: UUID,
    user_ids: list[UUID],
    household_id: UUID | None,
    month: Period,
    today: date,
) -> schemas.BudgetPace:
    """Work out a month's spending against a scope's budgets, with a projection.

    :param session: A session for the viewer.
    :param user_id: The viewer; their groups and overrides apply to group budgets.
    :param user_ids: The scope's users, from resolve_scope.
    :param household_id: The household whose budgets apply; None for the viewer's own.
    :param month: The month.
    :param today: Today in Amsterdam.
    :return: The month's pace.
    :raises OverflowError: When the history months do not fit in a timestamp.
    """
    history_start = previous_periods(month, MAX_HISTORY_MONTHS)[-1].start
    as_of = None if today < month.start else min(today, month.end)
    first_at = await session.scalar(
        select(func.min(Receipt.purchased_at)).where(Receipt.user_id.in_(user_ids), counted())
    )
    first_day = first_at.astimezone(AMSTERDAM).date() if first_at is not None else None
    totals = await _daily_totals(session, user_ids, history_start, month.end)
    pace = month_pace(month, as_of, totals, first_day)

    budgets = await _load(session, user_id, household_id)
    keyed = [row for row in budgets if row.category_key is not None]
    categories: list[schemas.CategoryPace] = []
    if keyed:
        lines = (
            await load_lines(session, user_ids, month.start, as_of, user_id)
            if as_of is not None
            else []
        )
        names = await _category_names(session, [row.category_key or "" for row in keyed])
        for row in keyed:
            key = row.category_key or ""
            spent = _category_spent(lines, key)
            projected = None
            if pace.method == "complete":
                projected = spent
            elif pace.share is not None:
                projected = project(spent, pace.share)
            categories.append(
                schemas.CategoryPace(
                    key=key,
                    name=names.get(key),
                    budget_cents=row.amount_cents,
                    spent_cents=spent,
                    projected_cents=projected,
                )
            )
    return schemas.BudgetPace(
        month_start=month.start,
        month_end=month.end,
        as_of=as_of,
        spent_cents=pace.spent_cents,
        projected_cents=pace.projected_cents,
        method=pace.method,
        share=pace.share,
        budget_cents=next((row.amount_cents for row in budgets if row.category_key is None), None),
        categories=categories,
    )
