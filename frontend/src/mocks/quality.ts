import type { RequestHandler } from "msw";
import type { DataQuality, EstimatedProduct, Line, UncategorizedProduct } from "../api/types";
import type { MockDb } from "./db";
import { json, route } from "./route";

/** Users that share a household with the viewer, the viewer included. */
function visibleUsers(db: MockDb, viewer: string): Set<string> {
  const ids = new Set([viewer]);
  for (const h of db.households) {
    if (h.members.some((m) => m.user_id === viewer)) for (const m of h.members) ids.add(m.user_id);
  }
  return ids;
}

/** The lines of one product, newest last. */
function byProduct(lines: Line[]): Map<number, Line[]> {
  const map = new Map<number, Line[]>();
  for (const l of [...lines].sort((a, b) => a.purchased_at.localeCompare(b.purchased_at))) {
    map.set(l.hq_id, [...(map.get(l.hq_id) ?? []), l]);
  }
  return map;
}

const spent = (lines: Line[]) => lines.reduce((s, l) => s + l.net_cents, 0);
const biggestFirst = (a: { spent_cents: number; hq_id: number }, b: { spent_cents: number; hq_id: number }) =>
  b.spent_cents - a.spent_cents || a.hq_id - b.hq_id;

/**
 * What GET /api/data-quality answers for the viewer.
 *
 * Products come from every line the viewer sees and leave the lists once the
 * viewer fixes them; the other lists are the viewer's own.
 */
export function dataQuality(db: MockDb, viewer: string): DataQuality {
  const users = visibleUsers(db, viewer);
  const fixed = new Set(db.overrides.filter((o) => o.user_id === viewer).map((o) => o.hq_id));
  const open = db.lines.filter((l) => users.has(l.user_id) && !fixed.has(l.hq_id));
  const uncategorized: UncategorizedProduct[] = [];
  for (const [hq_id, lines] of byProduct(open.filter((l) => l.category_path.length === 0))) {
    const last = lines[lines.length - 1];
    const suggestion = db.suggestions?.find((s) => s.hq_id === hq_id);
    uncategorized.push({
      hq_id,
      webshop_id: last.webshop_id,
      name: last.name,
      title: last.title,
      reason: last.webshop_id === null ? "unresolved" : "no_category",
      spent_cents: spent(lines),
      last_bought_at: last.purchased_at,
      suggestion: suggestion ? { path: suggestion.path, title: suggestion.title } : null,
    });
  }
  const estimated: EstimatedProduct[] = [];
  for (const [hq_id, lines] of byProduct(open.filter((l) => l.category_estimated && l.webshop_id !== null))) {
    const last = lines[lines.length - 1];
    const product = db.products.find((p) => p.webshop_id === last.webshop_id);
    estimated.push({
      hq_id,
      webshop_id: last.webshop_id!,
      name: last.name,
      title: last.title ?? last.name,
      path: last.category_path,
      source_title: product?.estimated_from ?? null,
      score: product?.estimated_from ? 0.9 : null,
      spent_cents: spent(lines),
      last_bought_at: last.purchased_at,
    });
  }
  const account = db.ahAccounts[viewer];
  return {
    unparsed: (db.unparsed ?? []).filter((u) => u.user_id === viewer).map(({ user_id: _u, ...item }) => item),
    uncategorized: uncategorized.sort(biggestFirst),
    estimated: estimated.sort(biggestFirst),
    unreconciled: (db.unreconciled ?? []).filter((r) => r.user_id === viewer).map(({ user_id: _u, ...r }) => r),
    sync_warnings: (account?.last_sync_warning ?? "").split("; ").filter(Boolean),
    last_sync_at: account?.last_sync_at ?? null,
  };
}

/** The handler of GET /api/data-quality. */
export function qualityHandlers(db: MockDb): RequestHandler[] {
  return [route(db, "get", "/api/data-quality", (ctx) => json(dataQuality(ctx.db, ctx.viewer)))];
}
