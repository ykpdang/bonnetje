import type { CategoryNode, LineGroup, Line } from "../api/types";
import type { MockDb, StoredGroup } from "./db";

/** The path of a taxonomy node, top level first. Empty when the node is unknown. */
export function pathOf(db: MockDb, id: number): CategoryNode[] {
  const byId = new Map(db.taxonomy.map((n) => [n.id, n]));
  const path: CategoryNode[] = [];
  let node = byId.get(id);
  while (node) {
    path.unshift({ id: node.id, name: node.name });
    node = node.parent_id === null ? undefined : byId.get(node.parent_id);
  }
  return path;
}

export function lineGroupOf(g: StoredGroup): LineGroup {
  return { key: `group:${g.id}`, kind: "group", name: g.name, color: g.color, rest: false };
}

const UNKNOWN: LineGroup = { key: "unknown", kind: "unknown", name: "", color: null, rest: false };

/**
 * Work out the group and drill path of a line for one viewer.
 *
 * Rules, in order: an override to a group wins; an override to a taxonomy
 * node replaces the path; an empty path is unknown; the deepest path node
 * that is in one of the viewer's groups decides; otherwise the AH top level
 * is used, flagged as a rest when a deeper node of it is in a group.
 */
export function resolveLine(
  db: MockDb,
  viewer: string,
  line: Line,
): Pick<Line, "group" | "drill_path"> {
  const groups = db.groups.filter((g) => g.user_id === viewer);
  const override = db.overrides.find((o) => o.user_id === viewer && o.hq_id === line.hq_id);

  if (override?.group_id) {
    const g = groups.find((x) => x.id === override.group_id);
    if (g) return { group: lineGroupOf(g), drill_path: [] };
  }

  let path = line.category_path;
  if (override?.taxonomy_id != null) {
    const overridden = pathOf(db, override.taxonomy_id);
    if (overridden.length) path = overridden;
  }
  if (path.length === 0) return { group: UNKNOWN, drill_path: [] };

  const groupOfNode = new Map<number, StoredGroup>();
  for (const g of groups) for (const id of g.taxonomy_ids) groupOfNode.set(id, g);

  for (let i = path.length - 1; i >= 0; i--) {
    const g = groupOfNode.get(path[i].id);
    if (g) return { group: lineGroupOf(g), drill_path: path.slice(i) };
  }

  const top = path[0];
  const parent = new Map(db.taxonomy.map((n) => [n.id, n.parent_id]));
  const hasGroupedDescendant = [...groupOfNode.keys()].some((id) => {
    let p = parent.get(id) ?? null;
    while (p !== null) {
      if (p === top.id) return true;
      p = parent.get(p) ?? null;
    }
    return false;
  });
  return {
    group: { key: `ah:${top.id}`, kind: "ah", name: top.name, color: null, rest: hasGroupedDescendant },
    drill_path: path.slice(1),
  };
}
