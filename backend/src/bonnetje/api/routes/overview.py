"""The user's own overview layout: GET, PUT and DELETE /api/overview-layout.

The layout belongs to the user, not to a scope: the same widgets show for "me" and for a
household, each with the data of the scope picked.
"""

from fastapi import APIRouter
from pydantic import ValidationError
from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert

from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db
from bonnetje.db.models import OverviewLayout

router = APIRouter()


@router.get("/overview-layout")
async def get_layout(user_id: CurrentUser, session: Db) -> schemas.OverviewLayout | None:
    """Return the user's saved overview layout.

    :param user_id: The logged-in user.
    :param session: A session for that user; overview_layout has row-level security.
    :return: The layout as saved; None when the user saved none, or saved one in a form this
        version does not read, so the app shows its default.
    """
    row = await session.get(OverviewLayout, user_id)
    if row is None:
        return None
    try:
        return schemas.OverviewLayout.model_validate(row.layout)
    except ValidationError:
        return None


@router.put("/overview-layout")
async def put_layout(
    body: schemas.OverviewLayout, user_id: CurrentUser, session: Db
) -> schemas.OverviewLayout:
    """Save the user's overview layout, replacing the one saved before.

    :param body: The widgets in order, each shown or hidden.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The layout as saved.
    :raises ApiError: 422 invalid_request for an unknown version, a malformed widget id, a
        widget listed twice or too many widgets.
    """
    layout = body.model_dump(mode="json")
    await session.execute(
        insert(OverviewLayout)
        .values(user_id=user_id, layout=layout)
        .on_conflict_do_update(
            index_elements=[OverviewLayout.user_id],
            set_={"layout": layout, "updated_at": func.now()},
        )
    )
    return body


@router.delete("/overview-layout", status_code=204)
async def delete_layout(user_id: CurrentUser, session: Db) -> None:
    """Forget the user's saved overview layout, so the app's default applies again.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    """
    await session.execute(delete(OverviewLayout).where(OverviewLayout.user_id == user_id))
