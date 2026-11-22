"""The AH taxonomy, the caller's own category groups and their product overrides."""

from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.api import schemas
from bonnetje.api.deps import CurrentUser, Db, visible_user_ids
from bonnetje.api.errors import ApiError
from bonnetje.db.models import (
    CategoryGroup,
    CategoryGroupMember,
    HqProduct,
    HqSuggestion,
    LineOverride,
    ProductEstimate,
    ProductTaxonomy,
    ReceiptLine,
    Taxonomy,
)
from bonnetje.lines import category_nodes, load_category_tree, product_category

router = APIRouter()


async def _own_group(session: AsyncSession, user_id: UUID, group_id: UUID) -> CategoryGroup:
    group = await session.scalar(
        select(CategoryGroup).where(CategoryGroup.id == group_id, CategoryGroup.user_id == user_id)
    )
    if group is None:
        raise ApiError(404, "not_found", "Group not found")
    return group


async def _group_view(session: AsyncSession, group: CategoryGroup) -> schemas.Group:
    ids = await session.scalars(
        select(CategoryGroupMember.taxonomy_id)
        .where(
            CategoryGroupMember.group_id == group.id, CategoryGroupMember.user_id == group.user_id
        )
        .order_by(CategoryGroupMember.taxonomy_id)
    )
    return schemas.Group(
        id=group.id, name=group.name, color=group.color or "", taxonomy_ids=list(ids)
    )


async def _require_taxonomy(session: AsyncSession, taxonomy_id: int) -> None:
    if await session.get(Taxonomy, taxonomy_id) is None:
        raise ApiError(404, "not_found", "Category not found")


@router.get("/taxonomy")
async def taxonomy(user_id: CurrentUser, session: Db) -> list[schemas.TaxonomyNode]:
    """Return the AH categories on the paths of products the caller or a co-member bought.

    A product without an AH category adds its estimated category, and the caller's own
    product fixes add the categories they put products in.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The nodes, ancestors included, ordered by id. group_id is the caller's own
        group for the node, if any.
    """
    user_ids = await visible_user_ids(user_id, session)
    leaves = set(
        await session.scalars(
            select(product_category())
            .select_from(HqProduct)
            .join(ReceiptLine, ReceiptLine.hq_id == HqProduct.hq_id)
            .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == HqProduct.webshop_id)
            .outerjoin(ProductEstimate, ProductEstimate.webshop_id == HqProduct.webshop_id)
            .where(ReceiptLine.user_id.in_(user_ids), product_category().is_not(None))
            .distinct()
        )
    )
    leaves.update(
        await session.scalars(
            select(LineOverride.taxonomy_id).where(
                LineOverride.user_id == user_id, LineOverride.taxonomy_id.is_not(None)
            )
        )
    )
    tree = await load_category_tree(session)
    wanted = {node_id for leaf in leaves if leaf is not None for node_id, _ in tree.path_of(leaf)}
    rows = await session.execute(
        select(CategoryGroupMember.taxonomy_id, CategoryGroupMember.group_id).where(
            CategoryGroupMember.user_id == user_id
        )
    )
    group_of = {taxonomy_id: group_id for taxonomy_id, group_id in rows}
    return [
        schemas.TaxonomyNode(
            id=node_id,
            name=tree.names[node_id],
            parent_id=tree.parent_of[node_id],
            group_id=group_of.get(node_id),
        )
        for node_id in sorted(wanted)
    ]


async def suggested_categories(
    session: AsyncSession, user_ids: list[UUID]
) -> dict[int, tuple[int, str | None, float | None]]:
    """Find suggested categories for receipt products that have none.

    A suggestion comes from AH's search: for a receipt product AH cannot resolve, by its
    receipt text; for a product AH gives no category and no estimate, by its title.

    :param session: A session for the caller.
    :param user_ids: The buyers whose receipt products are looked at.
    :return: (taxonomy id, title of the product it was taken from, score) per hq id.
    """
    resolved = (
        select(HqProduct.hq_id)
        .where(HqProduct.hq_id == HqSuggestion.hq_id, HqProduct.webshop_id.is_not(None))
        .exists()
    )
    bought = (
        select(ReceiptLine.id)
        .where(ReceiptLine.hq_id == HqSuggestion.hq_id, ReceiptLine.user_id.in_(user_ids))
        .exists()
    )
    texts = await session.execute(
        select(
            HqSuggestion.hq_id,
            HqSuggestion.taxonomy_id,
            HqSuggestion.source_title,
            HqSuggestion.score,
        ).where(HqSuggestion.taxonomy_id.is_not(None), bought, ~resolved)
    )
    products = await session.execute(
        select(
            ReceiptLine.hq_id,
            ProductEstimate.suggested_taxonomy_id,
            ProductEstimate.suggested_title,
            ProductEstimate.suggested_score,
        )
        .join(HqProduct, HqProduct.hq_id == ReceiptLine.hq_id)
        .join(ProductEstimate, ProductEstimate.webshop_id == HqProduct.webshop_id)
        .outerjoin(ProductTaxonomy, ProductTaxonomy.webshop_id == HqProduct.webshop_id)
        .where(
            ReceiptLine.user_id.in_(user_ids),
            ProductTaxonomy.webshop_id.is_(None),
            ProductEstimate.taxonomy_id.is_(None),
            ProductEstimate.suggested_taxonomy_id.is_not(None),
        )
        .distinct()
    )
    return {
        hq_id: (taxonomy_id, title, score)
        for hq_id, taxonomy_id, title, score in [*texts, *products]
        if hq_id is not None and taxonomy_id is not None
    }


@router.get("/category-suggestions")
async def category_suggestions(
    user_id: CurrentUser, session: Db
) -> list[schemas.CategorySuggestion]:
    """Return suggested categories for the caller's receipt products that have none.

    Only receipt products the caller or a co-member bought are included; see
    suggested_categories for where a suggestion comes from.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The suggestions, one per hq id, ordered by hq id.
    """
    found = await suggested_categories(session, await visible_user_ids(user_id, session))
    if not found:
        return []
    tree = await load_category_tree(session)
    return [
        schemas.CategorySuggestion(
            hq_id=hq_id,
            path=category_nodes(tree.path_of(taxonomy_id)),
            title=title or "",
            score=score or 0.0,
        )
        for hq_id, (taxonomy_id, title, score) in sorted(found.items())
        if tree.path_of(taxonomy_id)
    ]


@router.get("/groups")
async def list_groups(user_id: CurrentUser, session: Db) -> list[schemas.Group]:
    """Return the caller's groups.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The groups, ordered by name and then id.
    """
    groups = list(
        await session.scalars(
            select(CategoryGroup)
            .where(CategoryGroup.user_id == user_id)
            .order_by(CategoryGroup.name, CategoryGroup.id)
        )
    )
    members: dict[UUID, list[int]] = {group.id: [] for group in groups}
    rows = await session.execute(
        select(CategoryGroupMember.group_id, CategoryGroupMember.taxonomy_id)
        .where(CategoryGroupMember.user_id == user_id)
        .order_by(CategoryGroupMember.taxonomy_id)
    )
    for group_id, taxonomy_id in rows:
        members.setdefault(group_id, []).append(taxonomy_id)
    return [
        schemas.Group(
            id=group.id, name=group.name, color=group.color or "", taxonomy_ids=members[group.id]
        )
        for group in groups
    ]


@router.post("/groups", status_code=201)
async def create_group(
    body: schemas.GroupCreate, user_id: CurrentUser, session: Db
) -> schemas.Group:
    """Create a group.

    :param body: The name and color.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The new, empty group.
    """
    group = CategoryGroup(user_id=user_id, name=body.name, color=body.color)
    session.add(group)
    await session.flush()
    return await _group_view(session, group)


@router.patch("/groups/{group_id}")
async def update_group(
    group_id: UUID, body: schemas.GroupUpdate, user_id: CurrentUser, session: Db
) -> schemas.Group:
    """Rename or recolor one of the caller's groups.

    :param group_id: The group.
    :param body: The new name and/or color.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The group.
    :raises ApiError: 404 not_found when the group is not the caller's.
    """
    group = await _own_group(session, user_id, group_id)
    if body.name is not None:
        group.name = body.name
    if body.color is not None:
        group.color = body.color
    await session.flush()
    return await _group_view(session, group)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: UUID, user_id: CurrentUser, session: Db) -> Response:
    """Delete one of the caller's groups, with its members and the overrides into it.

    :param group_id: The group.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response.
    :raises ApiError: 404 not_found when the group is not the caller's.
    """
    group = await _own_group(session, user_id, group_id)
    await session.delete(group)
    await session.flush()
    return Response(status_code=204)


@router.put("/groups/{group_id}/members/{taxonomy_id}")
async def add_member(
    group_id: UUID, taxonomy_id: schemas.RowId, user_id: CurrentUser, session: Db
) -> schemas.Group:
    """Put an AH category in a group, taking it out of any other group of the caller.

    :param group_id: The group.
    :param taxonomy_id: The AH category, at any level.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The group.
    :raises ApiError: 404 not_found when the group is not the caller's or the category
        does not exist.
    """
    group = await _own_group(session, user_id, group_id)
    await _require_taxonomy(session, taxonomy_id)
    # The key is (user, category), so the category is in one group; this moves it.
    await session.execute(
        insert(CategoryGroupMember)
        .values(group_id=group_id, user_id=user_id, taxonomy_id=taxonomy_id)
        .on_conflict_do_update(
            index_elements=["user_id", "taxonomy_id"], set_={"group_id": group_id}
        )
    )
    return await _group_view(session, group)


@router.delete("/groups/{group_id}/members/{taxonomy_id}")
async def remove_member(
    group_id: UUID, taxonomy_id: schemas.RowId, user_id: CurrentUser, session: Db
) -> schemas.Group:
    """Take an AH category out of a group. Nothing happens if it is not in it.

    :param group_id: The group.
    :param taxonomy_id: The AH category.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The group.
    :raises ApiError: 404 not_found when the group is not the caller's.
    """
    group = await _own_group(session, user_id, group_id)
    member = await session.get(CategoryGroupMember, (group_id, taxonomy_id))
    if member is not None:
        await session.delete(member)
        await session.flush()
    return await _group_view(session, group)


@router.get("/overrides")
async def list_overrides(user_id: CurrentUser, session: Db) -> list[schemas.Override]:
    """Return the caller's product overrides.

    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The overrides, ordered by hq id.
    """
    rows = await session.scalars(
        select(LineOverride).where(LineOverride.user_id == user_id).order_by(LineOverride.hq_id)
    )
    return [
        schemas.Override(
            hq_id=row.hq_id, group_id=row.category_group_id, taxonomy_id=row.taxonomy_id
        )
        for row in rows
    ]


@router.put("/overrides/{hq_id}")
async def set_override(
    hq_id: schemas.HqId, body: schemas.OverrideSet, user_id: CurrentUser, session: Db
) -> schemas.Override:
    """Count a product toward one of the caller's groups or an AH category.

    :param hq_id: The product.
    :param body: Exactly one of group_id and taxonomy_id.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: The override.
    :raises ApiError: 404 not_found when the group is not the caller's or the category
        does not exist.
    """
    if body.group_id is not None:
        await _own_group(session, user_id, body.group_id)
    elif body.taxonomy_id is not None:
        await _require_taxonomy(session, body.taxonomy_id)
    insert_stmt = insert(LineOverride).values(
        user_id=user_id,
        hq_id=hq_id,
        category_group_id=body.group_id,
        taxonomy_id=body.taxonomy_id,
    )
    await session.execute(
        insert_stmt.on_conflict_do_update(
            index_elements=["user_id", "hq_id"],
            set_={"category_group_id": body.group_id, "taxonomy_id": body.taxonomy_id},
        )
    )
    return schemas.Override(hq_id=hq_id, group_id=body.group_id, taxonomy_id=body.taxonomy_id)


@router.delete("/overrides/{hq_id}", status_code=204)
async def delete_override(hq_id: schemas.HqId, user_id: CurrentUser, session: Db) -> Response:
    """Remove the caller's override for a product. Nothing happens if there is none.

    :param hq_id: The product.
    :param user_id: The logged-in user.
    :param session: A session for that user.
    :return: An empty 204 response.
    """
    override = await session.get(LineOverride, (user_id, hq_id))
    if override is not None:
        await session.delete(override)
        await session.flush()
    return Response(status_code=204)
