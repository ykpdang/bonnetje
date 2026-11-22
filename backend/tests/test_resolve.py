from uuid import uuid4

from bonnetje.categories.resolve import GroupInfo, resolve_line_group, rest_top_ids

X = GroupInfo(uuid4(), "X", "#111111")
Y = GroupInfo(uuid4(), "Y", "#222222")
SNACKS = GroupInfo(uuid4(), "Snacks", "#333333")

# 1 Groente > 2 Paprika, 1 Groente > 3 Broccoli, 10 Borrel > 11 Chips, 10 Borrel > 12 Nootjes
PARENT: dict[int, int | None] = {1: None, 2: 1, 3: 1, 10: None, 11: 10, 12: 10}
NAMES = {
    1: "Groente",
    2: "Paprika",
    3: "Broccoli",
    10: "Borrel, chips, snacks",
    11: "Chips",
    12: "Nootjes",
}


def path_of(node_id: int) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    cur: int | None = node_id
    while cur is not None:
        out.insert(0, (cur, NAMES[cur]))
        cur = PARENT[cur]
    return out


def resolve(path, override=None, memberships=None, groups=None, rest_tops=None):
    return resolve_line_group(
        path,
        override,
        memberships or {},
        groups or {},
        rest_tops or set(),
        path_of,
    )


def test_override_to_group():
    group, drill, _ = resolve(
        path_of(2), override=(X.id, None), groups={X.id: X}, memberships={2: Y}
    )
    assert group.kind == "group"
    assert group.key == f"group:{X.id}"
    assert group.name == "X"
    assert group.color == "#111111"
    assert drill == []


def test_override_to_taxonomy():
    group, drill, effective = resolve(path_of(2), override=(None, 11))
    assert effective == path_of(11)
    assert group.kind == "ah"
    assert group.key == "ah:10"
    assert drill == [(11, "Chips")]


def test_empty_path_is_unknown():
    group, drill, _ = resolve([])
    assert group.kind == "unknown"
    assert group.key == "unknown"
    assert group.name == ""
    assert group.color is None
    assert drill == []


def test_member_node_gives_group():
    group, drill, effective = resolve(path_of(2), memberships={2: X})
    assert group.key == f"group:{X.id}"
    assert drill == [(2, "Paprika")]
    assert effective == path_of(2)


def test_no_group_gives_ah_top():
    group, drill, _ = resolve(path_of(2))
    assert group.kind == "ah"
    assert group.key == "ah:1"
    assert group.name == "Groente"
    assert group.color is None
    assert group.rest is False
    assert drill == [(2, "Paprika")]


def test_deepest_wins():
    memberships = {1: X, 2: Y}
    paprika, drill, _ = resolve(path_of(2), memberships=memberships)
    broccoli, broccoli_drill, _ = resolve(path_of(3), memberships=memberships)
    assert paprika.key == f"group:{Y.id}"
    assert drill == [(2, "Paprika")]
    assert broccoli.key == f"group:{X.id}"
    assert broccoli_drill == [(1, "Groente"), (3, "Broccoli")]


def test_rest_flag():
    memberships = {11: SNACKS}
    rest_tops = rest_top_ids(memberships, PARENT)
    assert rest_tops == {10}
    group, _, _ = resolve(path_of(12), memberships=memberships, rest_tops=rest_tops)
    assert group.kind == "ah"
    assert group.rest is True
    chips, _, _ = resolve(path_of(11), memberships=memberships, rest_tops=rest_tops)
    assert chips.kind == "group"
    assert chips.rest is False


def test_top_level_in_group_no_rest():
    memberships = {10: SNACKS, 11: SNACKS}
    assert rest_top_ids(memberships, PARENT) == set()
