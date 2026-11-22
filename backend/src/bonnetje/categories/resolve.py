"""Decide which group a receipt line counts toward, and which category levels to show."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

type Path = list[tuple[int, str]]


@dataclass(frozen=True)
class GroupInfo:
    id: UUID
    name: str
    color: str


@dataclass(frozen=True)
class ResolvedGroup:
    key: str
    kind: Literal["group", "ah", "unknown"]
    name: str
    color: str | None
    rest: bool


_UNKNOWN = ResolvedGroup(key="unknown", kind="unknown", name="", color=None, rest=False)


def _group(info: GroupInfo) -> ResolvedGroup:
    return ResolvedGroup(
        key=f"group:{info.id}", kind="group", name=info.name, color=info.color, rest=False
    )


def rest_top_ids(memberships: dict[int, GroupInfo], parent_of: dict[int, int | None]) -> set[int]:
    """Find AH top-level categories that are split by a user's groups.

    :return: IDs of top-level nodes that are in no group themselves but have a
        strict descendant that is in a group.
    """
    tops: set[int] = set()
    for node_id in memberships:
        top = node_id
        seen = {node_id}
        parent = parent_of.get(top)
        while parent is not None and parent not in seen:
            seen.add(parent)
            top = parent
            parent = parent_of.get(top)
        if top != node_id and top not in memberships:
            tops.add(top)
    return tops


def resolve_line_group(
    path: Path,
    override: tuple[UUID | None, int | None] | None,
    memberships: dict[int, GroupInfo],
    groups: dict[UUID, GroupInfo],
    rest_tops: set[int],
    path_of: Callable[[int], Path],
) -> tuple[ResolvedGroup, Path, Path]:
    """Resolve the group, drill path and effective path of one line.

    :param path: The line's AH category path, top level first.
    :param override: The user's override as (group_id, taxonomy_id), if any.
    :param memberships: Category node ID to the user's group containing it.
    :param groups: The user's groups by ID.
    :param rest_tops: Top-level IDs from rest_top_ids.
    :param path_of: Gives the path of a taxonomy node, top level first.
    :return: (group, drill_path, effective_path).
    """
    if override is not None:
        group_id, taxonomy_id = override
        if group_id is not None and group_id in groups:
            return _group(groups[group_id]), [], path
        if taxonomy_id is not None:
            overridden = path_of(taxonomy_id)
            if overridden:
                path = overridden

    if not path:
        return _UNKNOWN, [], path

    for i in range(len(path) - 1, -1, -1):
        info = memberships.get(path[i][0])
        if info is not None:
            return _group(info), path[i:], path

    top_id, top_name = path[0]
    resolved = ResolvedGroup(
        key=f"ah:{top_id}",
        kind="ah",
        name=top_name,
        color=None,
        rest=top_id in rest_tops,
    )
    return resolved, path[1:], path
