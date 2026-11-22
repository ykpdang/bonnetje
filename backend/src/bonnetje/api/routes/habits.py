"""Shopping habits: GET /api/habits."""

from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from bonnetje.analytics import config
from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Scope
from bonnetje.db.models import Receipt
from bonnetje.insights.habits import (
    build_window,
    habits,
    rhythm_start,
    storage_needed,
    use_by_products,
)
from bonnetje.lines import counted, load_lines, load_receipts
from bonnetje.periods import AMSTERDAM, amsterdam_range

router = APIRouter()


@router.get("/habits")
async def get_habits(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    day: Annotated[str | None, Query(alias="date", pattern=DATE_PATTERN)] = None,
) -> schemas.Habits:
    """Return the scope's shopping habits over the year up to a day.

    :param user_id: The logged-in user; their groups and overrides apply.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param day: The last day of the year looked at, YYYY-MM-DD; today when left out or
        later than today.
    :return: The habits.
    :raises ApiError: 422 invalid_request when the day does not exist or is out of range;
        404 not_found for a household the user is not in.
    """
    today = datetime.now(AMSTERDAM).date()
    try:
        end = min(date.fromisoformat(day), today) if day else today
        amsterdam_range(rhythm_start(end), end)
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_request", "date must be a real date in range") from None
    user_ids = await resolve_scope(scope, user_id, session)
    window_from = end - timedelta(days=config.HABIT_WINDOW_DAYS - 1)
    lines = await load_lines(session, user_ids, window_from, end, user_id)
    receipts = await load_receipts(session, user_ids, rhythm_start(end), end)
    first = await session.scalar(
        select(func.min(Receipt.purchased_at)).where(Receipt.user_id.in_(user_ids), counted())
    )
    window = build_window(lines, receipts, end)
    use_by = await use_by_products(session, storage_needed(window))
    first_day = first.astimezone(AMSTERDAM).date() if first is not None else None
    return habits(window, first_day, use_by)
