"""GET /api/anomalies: spending findings for a period, computed on each request."""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from bonnetje.analytics.anomalies import AnalyticsInput, history_start, run_detectors
from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, resolve_scope
from bonnetje.api.errors import ApiError
from bonnetje.api.routes.data import DATE_PATTERN, Scope
from bonnetje.db.models import Receipt
from bonnetje.lines import counted, load_lines, load_receipts
from bonnetje.periods import AMSTERDAM, PeriodKind, amsterdam_range, period_for

router = APIRouter()


@router.get("/anomalies")
async def anomalies(
    user_id: CurrentUser,
    session: Db,
    scope: Scope,
    period: Annotated[PeriodKind, Query()],
    day: Annotated[str, Query(alias="date", pattern=DATE_PATTERN)],
) -> list[schemas.Finding]:
    """Return the unusual things in the scope's week, month or year.

    :param user_id: The logged-in user; their groups and overrides apply.
    :param session: A session for that user.
    :param scope: "me" or "household:<uuid>".
    :param period: "week", "month" or "year".
    :param day: Any day in the period, YYYY-MM-DD.
    :return: The findings ranked by run_detectors, at most MAX_FINDINGS for the period.
    :raises ApiError: 422 invalid_request when the day does not exist or the history
        does not fit in a timestamp; 404 not_found for a household the user is not in.
    """
    try:
        inside = date.fromisoformat(day)
    except ValueError:
        raise ApiError(422, "invalid_request", "date must be a real date") from None
    today = datetime.now(AMSTERDAM).date()
    try:
        current = period_for(period, inside)
        start = history_start(current)
        amsterdam_range(start, current.end)
    except OverflowError:
        raise ApiError(422, "invalid_request", "date is out of range") from None
    user_ids = await resolve_scope(scope, user_id, session)

    first_at = await session.scalar(
        select(func.min(Receipt.purchased_at)).where(Receipt.user_id.in_(user_ids), counted())
    )
    if first_at is None:
        return []
    lines = await load_lines(session, user_ids, start, current.end, user_id)
    receipts = await load_receipts(session, user_ids, start, current.end)
    return run_detectors(
        AnalyticsInput(
            current,
            lines,
            receipts,
            first_at.astimezone(AMSTERDAM).date(),
            today=today,
        )
    )
