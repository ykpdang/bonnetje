import { http, HttpResponse, type RequestHandler } from "msw";
import type {
  AhAccount,
  BudgetsUpdate,
  CatalogueList,
  CatalogueRow,
  Group,
  Household,
  Line,
  Me,
  Override,
  OverviewLayout,
  ProductDetail,
  ProductList,
  ProductRow,
  Purchase,
  Receipt,
  ReceiptDetail,
  Role,
  TaxonomyNode,
} from "../api/types";
import { amsterdamDay, isDay } from "../lib/periods";
import { accountHandlers, meOf } from "./accounts";
import { alternativeHandlers } from "./alternatives";
import { appSettingHandlers } from "./appSettings";
import { bonusHandlers } from "./bonus";
import { countedLines, makeDb, type MockDb, type StoredGroup } from "./db";
import {
  budgetOwner,
  budgetPace,
  budgetProblem,
  budgetsView,
  canEditBudgets,
  deposits,
  habitsFor,
  yearReview,
} from "./insights";
import { qualityHandlers } from "./quality";
import { pathOf, resolveLine } from "./resolve";
import { inViewerStore, storeHandlers, storeStatus } from "./stores";
import { bodyOf, fail, invalid, json, noContent, notFound, route, scopeUsers, type Ctx, type Method } from "./route";

export { makeDb };

const CODE_URL = /login-exit\?code=([0-9a-fA-F-]{36})/g;
const BARE_UUID = /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g;
/** A code the mock treats as rejected by AH. */
const REJECTED_CODE = "00000000-0000-0000-0000-000000000000";
const INVITE_DAYS = 7;
const CSV_COLUMNS = [
  "date",
  "receipt_id",
  "member",
  "receipt_text",
  "product",
  "category_path",
  "group",
  "quantity",
  "weight",
  "unit_price",
  "amount",
  "discount_share",
  "net_amount",
  "excluded",
];

const notOwner = () => fail(403, "not_owner", "Only an owner can do this");

// ---- helpers over the db ----

const userName = (db: MockDb, id: string) => db.users.find((u) => u.id === id)?.display_name ?? "";

/** Users that share a household with the viewer, the viewer included. */
function visibleUsers(db: MockDb, viewer: string): Set<string> {
  const ids = new Set([viewer]);
  for (const h of db.households) {
    if (h.members.some((m) => m.user_id === viewer)) for (const m of h.members) ids.add(m.user_id);
  }
  return ids;
}

function inRange(url: URL, iso: string): boolean {
  const from = url.searchParams.get("from");
  const to = url.searchParams.get("to");
  const day = amsterdamDay(iso);
  return (!from || day >= from) && (!to || day <= to);
}

const byTimeThenId = (a: Line, b: Line) =>
  a.purchased_at < b.purchased_at ? -1 : a.purchased_at > b.purchased_at ? 1 : a.id - b.id;

function withGroups(ctx: Ctx, line: Line): Line {
  const fixed = ctx.db.overrides.some((o) => o.user_id === ctx.viewer && o.hq_id === line.hq_id);
  return {
    ...line,
    ...resolveLine(ctx.db, ctx.viewer, line),
    category_estimated: line.category_estimated && !fixed,
  };
}

/** Whether the receipt of a line is excluded from statistics. */
const isExcluded = (db: MockDb, receiptId: number) => db.receipts.some((r) => r.id === receiptId && r.excluded);

/** The scope's lines in the days; lines of excluded receipts only when asked, flagged. */
function scopedLines(ctx: Ctx, includeExcluded = false): Line[] {
  const users = new Set(scopeUsers(ctx));
  return (includeExcluded ? ctx.db.lines : countedLines(ctx.db))
    .filter((l) => users.has(l.user_id) && inRange(ctx.url, l.purchased_at))
    .sort(byTimeThenId)
    .map((l) => ({ ...withGroups(ctx, l), excluded: isExcluded(ctx.db, l.receipt_id) }));
}

/** Tidy tags as the backend does: one space inside, once regardless of case, the user's earlier spelling. */
function tidyTags(db: MockDb, viewer: string, tags: string[]): string[] {
  const known = new Map<string, string>();
  for (const r of db.receipts) {
    if (r.user_id !== viewer) continue;
    for (const tag of r.tags) if (!known.has(tag.toLowerCase())) known.set(tag.toLowerCase(), tag);
  }
  const out = new Map<string, string>();
  for (const raw of tags) {
    const text = raw.trim().split(/\s+/).join(" ");
    if (!out.has(text.toLowerCase())) out.set(text.toLowerCase(), known.get(text.toLowerCase()) ?? text);
  }
  return [...out.values()].sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()) || a.localeCompare(b));
}

const newestFirst = (a: Receipt, b: Receipt) =>
  a.purchased_at < b.purchased_at ? 1 : a.purchased_at > b.purchased_at ? -1 : b.id - a.id;

/** A number query parameter, or null when it is missing. */
function numberParam(url: URL, key: string): number | null {
  const v = url.searchParams.get(key);
  return v === null || v === "" ? null : Number(v);
}

/** The scope's receipts in the days, with the sort and filters of GET /api/receipts. */
function scopedReceipts(ctx: Ctx): Receipt[] {
  const users = new Set(scopeUsers(ctx));
  const { url } = ctx;
  const bounds = (min: string, max: string) => [numberParam(url, min), numberParam(url, max)] as const;
  const [minTotal, maxTotal] = bounds("min_total", "max_total");
  const [minItems, maxItems] = bounds("min_items", "max_items");
  for (const [low, high] of [
    [minTotal, maxTotal],
    [minItems, maxItems],
  ]) {
    if (low !== null && high !== null && low > high) invalid("a minimum must not be above its maximum");
  }
  const stores = url.searchParams.getAll("store");
  const tags = url.searchParams.getAll("tag").map((t) => t.toLowerCase());
  const excluded = url.searchParams.get("excluded");
  if (excluded !== null && excluded !== "include" && excluded !== "only") {
    invalid("excluded: Input should be 'include' or 'only'");
  }
  const sort = url.searchParams.get("sort") ?? "date";
  const order = url.searchParams.get("order") ?? (sort === "store" ? "asc" : "desc");
  const value = (r: Receipt): number | string | null =>
    sort === "total" ? r.total_cents : sort === "items" ? r.line_count : sort === "store" ? r.store : r.purchased_at;
  const sign = order === "asc" ? 1 : -1;
  return ctx.db.receipts
    .filter((r) => users.has(r.user_id) && inRange(url, r.purchased_at))
    .filter((r) => minTotal === null || r.total_cents >= minTotal)
    .filter((r) => maxTotal === null || r.total_cents <= maxTotal)
    .filter((r) => minItems === null || r.line_count >= minItems)
    .filter((r) => maxItems === null || r.line_count <= maxItems)
    .filter((r) => stores.length === 0 || (r.store !== null && stores.includes(r.store)))
    .filter((r) => tags.length === 0 || r.tags.some((t) => tags.includes(t.toLowerCase())))
    .filter((r) => (excluded === "only" ? r.excluded : excluded === "include" || !r.excluded))
    .sort((a, b) => {
      const x = value(a);
      const y = value(b);
      if (x !== y) {
        if (x === null) return 1;
        if (y === null) return -1;
        return (x < y ? -1 : 1) * sign;
      }
      return newestFirst(a, b);
    });
}

/** Lower case without accents, as the product search compares text. */
const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** Whether a list asks for only the products the viewer's store carries. */
const onlyInStore = (ctx: Ctx) => ctx.url.searchParams.get("in_store") === "true";

/** The scope's products with totals, as GET /api/products lists them. */
function scopedProducts(ctx: Ctx): ProductList {
  const users = new Set(scopeUsers(ctx));
  const p = ctx.url.searchParams;
  const words = fold(p.get("q") ?? "").split(/\s+/).filter(Boolean);
  const taxonomyId = p.get("taxonomy_id") === null ? null : Number(p.get("taxonomy_id"));
  const group = p.get("group");
  const keyOf = (l: Line) => (l.webshop_id !== null ? `w:${l.webshop_id}` : `h:${l.hq_id}`);
  // Excluded purchases are listed but left out of the totals.
  const all = ctx.db.lines.filter((l) => users.has(l.user_id)).sort(byTimeThenId);
  const pathOfLine = (l: Line) => {
    const override = ctx.db.overrides.find((o) => o.user_id === ctx.viewer && o.hq_id === l.hq_id);
    return override?.taxonomy_id != null ? pathOf(ctx.db, override.taxonomy_id) : l.category_path;
  };
  const lines = all
    .filter((l) => inRange(ctx.url, l.purchased_at))
    .map((l) => withGroups(ctx, l))
    .filter((l) => taxonomyId === null || pathOfLine(l).some((n) => n.id === taxonomyId))
    .filter((l) => group === null || l.group.key === group);
  const byKey = new Map<string, Line[]>();
  for (const l of lines) byKey.set(keyOf(l), [...(byKey.get(keyOf(l)) ?? []), l]);
  const newest = new Map(all.map((l) => [keyOf(l), l]));
  const rows: ProductRow[] = [...byKey.values()]
    .map((ls) => {
      const last = newest.get(keyOf(ls[0]))!;
      const product = ctx.db.products.find((x) => x.webshop_id === last.webshop_id);
      const counted = ls.filter((l) => !isExcluded(ctx.db, l.receipt_id));
      return {
        webshop_id: last.webshop_id,
        hq_id: Math.min(...ls.map((l) => l.hq_id)),
        title: product?.title ?? null,
        name: last.name,
        brand: product?.brand ?? null,
        sales_unit_size: product?.sales_unit_size ?? null,
        image_url: product?.image_url ?? null,
        spent_cents: counted.reduce((s, l) => s + l.net_cents, 0),
        times_bought: new Set(counted.map((l) => l.receipt_id)).size,
        excluded_times: new Set(ls.filter((l) => isExcluded(ctx.db, l.receipt_id)).map((l) => l.receipt_id)).size,
        last_bought_at: ls.map((l) => l.purchased_at).sort().at(-1)!,
        shelf_price_cents: last.shelf_price_cents,
        weighed: last.weight_amount !== null,
        category_estimated: ls.some((l) => l.category_estimated),
        texts: ls.map((l) => l.name),
      };
    })
    .filter((row) =>
      words.every((w) => [row.title ?? "", row.brand ?? "", ...row.texts].some((text) => fold(text).includes(w))),
    )
    .filter((row) => !onlyInStore(ctx) || (row.webshop_id !== null && inViewerStore(ctx.db, ctx.viewer, row.webshop_id) === true))
    .map(({ texts: _texts, ...row }) => row);
  const name = (r: ProductRow) => (r.title ?? r.name).toLowerCase();
  const sort = p.get("sort") ?? "spent";
  rows.sort(
    (a, b) =>
      (sort === "times"
        ? b.times_bought - a.times_bought || b.spent_cents - a.spent_cents
        : sort === "last"
          ? b.last_bought_at.localeCompare(a.last_bought_at)
          : sort === "name"
            ? 0
            : b.spent_cents - a.spent_cents) || name(a).localeCompare(name(b)),
  );
  const offset = Number(p.get("offset") ?? 0);
  const limit = Number(p.get("limit") ?? 50);
  return { items: rows.slice(offset, offset + limit), total: rows.length };
}

/**
 * AH's range, as GET /api/catalogue/products lists it: the products of db.catalogueProducts
 * and every product in db.products, with how often the scope bought each: the row's own
 * times_bought plus the scope's receipts.
 */
function catalogueProducts(ctx: Ctx): CatalogueList {
  const users = new Set(scopeUsers(ctx));
  const p = ctx.url.searchParams;
  const words = fold(p.get("q") ?? "").split(/\s+/).filter(Boolean);
  const taxonomyId = p.get("taxonomy_id") === null ? null : Number(p.get("taxonomy_id"));
  const below = new Set<number>();
  if (taxonomyId !== null) {
    below.add(taxonomyId);
    for (let grew = true; grew; ) {
      grew = false;
      for (const n of ctx.db.taxonomy) {
        if (n.parent_id !== null && below.has(n.parent_id) && !below.has(n.id)) {
          below.add(n.id);
          grew = true;
        }
      }
    }
  }
  const counted = countedLines(ctx.db).filter((l) => users.has(l.user_id));
  const times = (webshopId: number) =>
    new Set(counted.filter((l) => l.webshop_id === webshopId).map((l) => l.receipt_id)).size;
  const own = ctx.db.products.map((x) => ({
    webshop_id: x.webshop_id,
    title: x.title,
    brand: x.brand,
    sales_unit_size: x.sales_unit_size,
    image_url: x.image_url,
    shelf_cents: null,
    unit_price_cents: null,
    unit_price_unit: null,
    times_bought: 0,
    taxonomy_id: null as number | null,
  }));
  const known = new Set((ctx.db.catalogueProducts ?? []).map((x) => x.webshop_id));
  const rows = [...(ctx.db.catalogueProducts ?? []), ...own.filter((x) => !known.has(x.webshop_id))]
    .filter((x) => taxonomyId === null || (x.taxonomy_id !== null && below.has(x.taxonomy_id)))
    .filter((x) => words.every((w) => [x.title, x.brand ?? ""].some((text) => fold(text).includes(w))))
    .filter((x) => !onlyInStore(ctx) || inViewerStore(ctx.db, ctx.viewer, x.webshop_id) === true)
    .map(({ taxonomy_id: _taxonomy, ...row }) => ({ ...row, times_bought: row.times_bought + times(row.webshop_id) }));
  const byName = (a: CatalogueRow, b: CatalogueRow) => fold(a.title).localeCompare(fold(b.title));
  const price = (r: CatalogueRow) => r.unit_price_cents ?? Number.POSITIVE_INFINITY;
  rows.sort(p.get("sort") === "price" ? (a, b) => price(a) - price(b) || byName(a, b) : byName);
  const offset = Number(p.get("offset") ?? 0);
  const limit = Number(p.get("limit") ?? 50);
  return { items: rows.slice(offset, offset + limit), total: rows.length };
}

const myGroups = (ctx: Ctx) => ctx.db.groups.filter((g) => g.user_id === ctx.viewer);

function publicGroup(g: StoredGroup): Group {
  return { id: g.id, name: g.name, color: g.color, taxonomy_ids: [...g.taxonomy_ids] };
}

function findGroup(ctx: Ctx, id: string): StoredGroup {
  return myGroups(ctx).find((g) => g.id === id) ?? notFound();
}

function householdOf(ctx: Ctx, id: string): Household {
  const h = ctx.db.households.find((x) => x.id === id);
  if (!h || !h.members.some((m) => m.user_id === ctx.viewer)) return notFound();
  return h;
}

function ownerHousehold(ctx: Ctx, id: string): Household {
  const h = householdOf(ctx, id);
  if (h.members.find((m) => m.user_id === ctx.viewer)?.role !== "owner") notOwner();
  return h;
}

const ownerCount = (h: Household) => h.members.filter((m) => m.role === "owner").length;

const euros = (cents: number) => (cents / 100).toFixed(2);

function csvField(value: string | number): string {
  const s = String(value);
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** The code in pasted text: the last `login-exit?code=` match, else the last bare UUID. */
function findCode(text: string): string | null {
  const urls = [...text.matchAll(CODE_URL)];
  if (urls.length) return urls[urls.length - 1][1];
  const bare = text.match(BARE_UUID);
  return bare ? bare[bare.length - 1] : null;
}

/**
 * Build the request handlers of the in-memory API for one database.
 *
 * Handlers mutate `db`, so give each test or session its own copy.
 *
 * :return: a handler for every contract endpoint.
 */
export function handlers(db: MockDb): RequestHandler[] {
  const r = (method: Method, path: string, fn: (ctx: Ctx) => Response | Promise<Response>) => route(db, method, path, fn);

  return [
    // ---- auth ----
    http.get("/auth/login", ({ request }) => {
      const next = new URL(request.url).searchParams.get("next") ?? "/";
      return HttpResponse.redirect(new URL(next, request.url).href, 302);
    }),
    http.get("/auth/callback", ({ request }) => {
      const next = new URL(request.url).searchParams.get("next") ?? "/";
      return HttpResponse.redirect(new URL(next, request.url).href, 302);
    }),
    http.post("/auth/logout", ({ request }) => {
      if (request.headers.get("X-Requested-With") !== "bonnetje") {
        return json({ detail: "csrf", message: "Missing X-Requested-With header" }, 403);
      }
      // The session stays, so the start page opens logged in again, as the demo has no login.
      return json({ redirect: import.meta.env.BASE_URL });
    }),
    ...accountHandlers(db),
    ...appSettingHandlers(db),
    ...alternativeHandlers(db),
    ...bonusHandlers(db),
    ...qualityHandlers(db),
    ...storeHandlers(db),

    // ---- reading ----
    r("get", "/api/me", ({ db, viewer }) => {
      const user = db.users.find((u) => u.id === viewer) ?? notFound();
      const me: Me = {
        ...meOf(db, user.id),
        households: db.households.flatMap((h) => {
          const m = h.members.find((x) => x.user_id === viewer);
          return m ? [{ id: h.id, name: h.name, role: m.role }] : [];
        }),
      };
      return json(me);
    }),

    r("get", "/api/summary", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const own = ctx.db.receipts.filter((x) => users.has(x.user_id));
      const times = own.map((x) => x.purchased_at).sort();
      return json({ first_purchase_at: times[0] ?? null, receipt_count: own.length });
    }),

    r("get", "/api/lines", (ctx) => json(scopedLines(ctx))),
    r("get", "/api/receipts", (ctx) => json(scopedReceipts(ctx))),
    r("get", "/api/products", (ctx) => json(scopedProducts(ctx))),
    r("get", "/api/catalogue/products", (ctx) => json(catalogueProducts(ctx))),

    r("get", "/api/stores", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const stores = ctx.db.receipts.flatMap((x) => (users.has(x.user_id) && x.store !== null ? [x.store] : []));
      return json([...new Set(stores)].sort());
    }),

    r("get", "/api/receipts/:id", (ctx) => {
      const receipt = ctx.db.receipts.find((x) => x.id === Number(ctx.params.id));
      if (!receipt || !visibleUsers(ctx.db, ctx.viewer).has(receipt.user_id)) return notFound();
      const lines = ctx.db.lines
        .filter((l) => l.receipt_id === receipt.id)
        .sort(byTimeThenId)
        .map((l) => ({ ...withGroups(ctx, l), excluded: receipt.excluded }));
      const detail: ReceiptDetail = {
        ...receipt,
        lines,
        discounts: lines
          .filter((l) => l.discount_share_cents < 0)
          .map((l) => ({ type: "BONUS", name: l.title ?? l.name, amount_cents: l.discount_share_cents })),
      };
      return json(detail);
    }),

    r("patch", "/api/receipts/:id", async (ctx) => {
      const receipt = ctx.db.receipts.find((x) => x.id === Number(ctx.params.id));
      if (!receipt || !visibleUsers(ctx.db, ctx.viewer).has(receipt.user_id)) return notFound();
      if (receipt.user_id !== ctx.viewer) return fail(403, "not_owner", "Only the receipt's owner can change it");
      const body = await bodyOf(ctx.request);
      if (body.excluded !== undefined && typeof body.excluded !== "boolean") return invalid("excluded must be true or false");
      if (body.tags !== undefined) {
        const tags = body.tags;
        if (!Array.isArray(tags) || tags.length > 10) return invalid("tags must be a list of at most 10");
        if (tags.some((t) => typeof t !== "string" || t.trim() === "" || t.trim().length > 40)) {
          return invalid("a tag has 1 to 40 characters");
        }
        receipt.tags = tidyTags(ctx.db, ctx.viewer, tags as string[]);
      }
      if (typeof body.excluded === "boolean") receipt.excluded = body.excluded;
      return json({ excluded: receipt.excluded, tags: receipt.tags });
    }),

    r("get", "/api/tags", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const counts = new Map<string, { tag: string; receipts: number }>();
      for (const r of ctx.db.receipts) {
        if (!users.has(r.user_id)) continue;
        for (const tag of r.tags) {
          const found = counts.get(tag.toLowerCase());
          if (found) {
            found.receipts += 1;
            if (tag < found.tag) found.tag = tag;
          } else counts.set(tag.toLowerCase(), { tag, receipts: 1 });
        }
      }
      return json(
        [...counts.values()].sort((a, b) => b.receipts - a.receipts || a.tag.toLowerCase().localeCompare(b.tag.toLowerCase())),
      );
    }),

    r("get", "/api/products/:id", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const product = ctx.db.products.find((p) => p.webshop_id === Number(ctx.params.id)) ?? notFound();
      const purchases: Purchase[] = ctx.db.lines
        .filter((l) => l.webshop_id === product.webshop_id && users.has(l.user_id))
        .sort(byTimeThenId)
        .map((l) => ({
          receipt_id: l.receipt_id,
          user_id: l.user_id,
          purchased_at: l.purchased_at,
          quantity: l.quantity,
          weight_amount: l.weight_amount,
          weight_unit: l.weight_unit,
          unit_price_cents: l.unit_price_cents,
          amount_cents: l.amount_cents,
          sales_unit_size: l.sales_unit_size,
          shelf_price_cents: l.shelf_price_cents,
          price_per_size_cents: l.price_per_size_cents,
          price_per_unit_cents: l.price_per_unit_cents,
          price_unit: l.price_unit,
          net_cents: l.net_cents,
          bonus: l.discount_flag !== null,
          excluded: isExcluded(ctx.db, l.receipt_id),
        }));
      const extras = ctx.db.productExtras?.[product.webshop_id];
      const detail: ProductDetail = {
        product,
        purchases,
        facts: extras?.facts ?? null,
        today: extras?.today ?? null,
        personal_offer: extras?.personal_offer ?? null,
        store: storeStatus(ctx.db, ctx.viewer, product.webshop_id),
      };
      return json(detail);
    }),

    r("get", "/api/anomalies", (ctx) => {
      scopeUsers(ctx);
      // Category spikes are found for months only.
      const week = ctx.url.searchParams.get("period") === "week";
      return json(week ? ctx.db.anomalies.filter((f) => f.kind !== "category_spike") : ctx.db.anomalies);
    }),

    r("get", "/api/export.csv", (ctx) => {
      const multi = ctx.url.searchParams.get("scope") !== "me";
      const rows = scopedLines(ctx, true).map((l) =>
        [
          amsterdamDay(l.purchased_at),
          l.receipt_id,
          multi ? userName(ctx.db, l.user_id) : "",
          l.name,
          l.title ?? "",
          l.category_path.map((n) => n.name).join(" > "),
          l.group.name,
          l.quantity,
          l.weight_amount ?? "",
          l.unit_price_cents === null ? "" : euros(l.unit_price_cents),
          euros(l.amount_cents),
          euros(l.discount_share_cents),
          euros(l.net_cents),
          l.excluded ? "yes" : "no",
        ]
          .map(csvField)
          .join(","),
      );
      return new HttpResponse([CSV_COLUMNS.join(","), ...rows].join("\r\n") + "\r\n", {
        headers: {
          "Content-Type": "text/csv; charset=utf-8",
          "Content-Disposition": 'attachment; filename="export.csv"',
        },
      });
    }),

    // ---- taxonomy, groups, overrides ----
    r("get", "/api/taxonomy", (ctx) => {
      const groupOf = new Map<number, string>();
      for (const g of myGroups(ctx)) for (const id of g.taxonomy_ids) groupOf.set(id, g.id);
      const nodes: TaxonomyNode[] = ctx.db.taxonomy.map((n) => ({
        id: n.id,
        name: n.name,
        parent_id: n.parent_id,
        group_id: groupOf.get(n.id) ?? null,
      }));
      return json(nodes);
    }),

    r("get", "/api/groups", (ctx) => json(myGroups(ctx).map(publicGroup))),

    r("post", "/api/groups", async (ctx) => {
      const body = await bodyOf(ctx.request);
      if (typeof body.name !== "string" || !body.name.trim()) invalid("name is required");
      if (typeof body.color !== "string" || !body.color) invalid("color is required");
      const group: StoredGroup = {
        id: crypto.randomUUID(),
        name: (body.name as string).trim(),
        color: body.color as string,
        taxonomy_ids: [],
        user_id: ctx.viewer,
      };
      ctx.db.groups.push(group);
      return json(publicGroup(group), 201);
    }),

    r("patch", "/api/groups/:id", async (ctx) => {
      const group = findGroup(ctx, ctx.params.id);
      const body = await bodyOf(ctx.request);
      if (typeof body.name === "string" && body.name.trim()) group.name = body.name.trim();
      if (typeof body.color === "string" && body.color) group.color = body.color;
      return json(publicGroup(group));
    }),

    r("delete", "/api/groups/:id", (ctx) => {
      const group = findGroup(ctx, ctx.params.id);
      ctx.db.groups = ctx.db.groups.filter((g) => g !== group);
      ctx.db.overrides = ctx.db.overrides.filter((o) => o.group_id !== group.id);
      return noContent();
    }),

    r("put", "/api/groups/:id/members/:taxonomyId", (ctx) => {
      const group = findGroup(ctx, ctx.params.id);
      const node = Number(ctx.params.taxonomyId);
      if (!ctx.db.taxonomy.some((n) => n.id === node)) return notFound();
      for (const g of myGroups(ctx)) g.taxonomy_ids = g.taxonomy_ids.filter((id) => id !== node);
      group.taxonomy_ids.push(node);
      return json(publicGroup(group));
    }),

    r("delete", "/api/groups/:id/members/:taxonomyId", (ctx) => {
      const group = findGroup(ctx, ctx.params.id);
      const node = Number(ctx.params.taxonomyId);
      group.taxonomy_ids = group.taxonomy_ids.filter((id) => id !== node);
      return json(publicGroup(group));
    }),

    r("get", "/api/category-suggestions", (ctx) => {
      const users = visibleUsers(ctx.db, ctx.viewer);
      const unknown = new Set(
        ctx.db.lines
          .filter((l) => users.has(l.user_id) && (l.webshop_id === null || l.category_path.length === 0))
          .map((l) => l.hq_id),
      );
      return json((ctx.db.suggestions ?? []).filter((s) => unknown.has(s.hq_id)));
    }),

    r("get", "/api/overrides", (ctx) =>
      json(
        ctx.db.overrides
          .filter((o) => o.user_id === ctx.viewer)
          .map<Override>(({ hq_id, group_id, taxonomy_id }) => ({ hq_id, group_id, taxonomy_id })),
      ),
    ),

    r("put", "/api/overrides/:hqId", async (ctx) => {
      const body = await bodyOf(ctx.request);
      const hasGroup = typeof body.group_id === "string";
      const hasNode = typeof body.taxonomy_id === "number";
      if (hasGroup === hasNode) invalid("Give exactly one of group_id and taxonomy_id");
      const override: Override = {
        hq_id: Number(ctx.params.hqId),
        group_id: hasGroup ? (body.group_id as string) : null,
        taxonomy_id: hasNode ? (body.taxonomy_id as number) : null,
      };
      if (override.group_id !== null) findGroup(ctx, override.group_id);
      if (override.taxonomy_id !== null && !ctx.db.taxonomy.some((n) => n.id === override.taxonomy_id)) {
        return notFound();
      }
      ctx.db.overrides = ctx.db.overrides.filter(
        (o) => !(o.user_id === ctx.viewer && o.hq_id === override.hq_id),
      );
      ctx.db.overrides.push({ ...override, user_id: ctx.viewer });
      return json(override);
    }),

    r("delete", "/api/overrides/:hqId", (ctx) => {
      const hq = Number(ctx.params.hqId);
      ctx.db.overrides = ctx.db.overrides.filter((o) => !(o.user_id === ctx.viewer && o.hq_id === hq));
      return noContent();
    }),

    // ---- AH account ----
    r("get", "/api/ah-account", (ctx) => json(ctx.db.ahAccounts[ctx.viewer])),

    r("post", "/api/ah-account/link", async (ctx) => {
      const body = await bodyOf(ctx.request);
      const code = typeof body.text === "string" ? findCode(body.text) : null;
      if (!code) fail(422, "no_code_found", "No login code found in the text");
      if (code === REJECTED_CODE) fail(422, "code_exchange_failed", "AH did not accept the code");
      const platform = body.platform ?? "ios";
      if (platform !== "ios" && platform !== "android") return invalid("Unknown platform");
      const account: AhAccount = {
        ...ctx.db.ahAccounts[ctx.viewer],
        status: "ok",
        platform,
        last_sync_error: null,
        sync: { state: "queued", done: 0, total: null },
      };
      ctx.db.ahAccounts[ctx.viewer] = account;
      return json(account);
    }),

    r("delete", "/api/ah-account", (ctx) => {
      ctx.db.ahAccounts[ctx.viewer] = {
        ...ctx.db.ahAccounts[ctx.viewer],
        status: "not_linked",
        platform: null,
        sync: { state: "idle", done: 0, total: null },
      };
      return noContent();
    }),

    r("post", "/api/sync", (ctx) => {
      const current = ctx.db.ahAccounts[ctx.viewer];
      if (current.status === "not_linked") fail(409, "not_linked", "The AH account is not linked");
      const account: AhAccount = { ...current, sync: { state: "queued", done: 0, total: null } };
      ctx.db.ahAccounts[ctx.viewer] = account;
      return json(account, 202);
    }),

    // ---- households ----
    r("post", "/api/households", async (ctx) => {
      const body = await bodyOf(ctx.request);
      if (typeof body.name !== "string" || !body.name.trim()) invalid("name is required");
      const household: Household = {
        id: crypto.randomUUID(),
        name: (body.name as string).trim(),
        members: [
          {
            user_id: ctx.viewer,
            display_name: userName(ctx.db, ctx.viewer),
            role: "owner",
            joined_at: ctx.db.now,
          },
        ],
      };
      ctx.db.households.push(household);
      return json(household, 201);
    }),

    r("get", "/api/households/:id", (ctx) => json(householdOf(ctx, ctx.params.id))),

    r("patch", "/api/households/:id", async (ctx) => {
      const household = ownerHousehold(ctx, ctx.params.id);
      const body = await bodyOf(ctx.request);
      if (typeof body.name !== "string" || !body.name.trim()) invalid("name is required");
      household.name = (body.name as string).trim();
      return json(household);
    }),

    r("delete", "/api/households/:id", (ctx) => {
      const household = ownerHousehold(ctx, ctx.params.id);
      ctx.db.households = ctx.db.households.filter((h) => h !== household);
      ctx.db.invites = ctx.db.invites.filter((i) => i.household_id !== household.id);
      return noContent();
    }),

    r("post", "/api/households/:id/invites", (ctx) => {
      const household = ownerHousehold(ctx, ctx.params.id);
      const token = crypto.randomUUID().replace(/-/g, "");
      const expires = new Date(new Date(ctx.db.now).getTime() + INVITE_DAYS * 86_400_000);
      const expires_at = expires.toISOString().replace(".000Z", "Z");
      ctx.db.invites.push({ token, household_id: household.id, created_by: ctx.viewer, expires_at, used: false });
      return json({ url: `${ctx.url.origin}/invite/${token}`, expires_at }, 201);
    }),

    r("get", "/api/invites/:token", (ctx) => {
      const invite = ctx.db.invites.find((i) => i.token === ctx.params.token);
      const household = invite && ctx.db.households.find((h) => h.id === invite.household_id);
      if (!invite || !household) return fail(404, "not_found", "Invite not found");
      if (invite.used || invite.expires_at < ctx.db.now) {
        return fail(410, "invite_invalid", "This invite is invalid or has expired");
      }
      return json({ household_name: household.name, inviter_name: userName(ctx.db, invite.created_by) });
    }),

    r("post", "/api/invites/:token/accept", async (ctx) => {
      if ((await bodyOf(ctx.request)).confirm !== true) invalid("confirm must be true");
      const invite = ctx.db.invites.find((i) => i.token === ctx.params.token);
      const household = invite && ctx.db.households.find((h) => h.id === invite.household_id);
      if (!invite || !household || invite.used || invite.expires_at < ctx.db.now) {
        return fail(410, "invite_invalid", "This invite is invalid or has expired");
      }
      invite.used = true;
      if (!household.members.some((m) => m.user_id === ctx.viewer)) {
        household.members.push({
          user_id: ctx.viewer,
          display_name: userName(ctx.db, ctx.viewer),
          role: "member",
          joined_at: ctx.db.now,
        });
      }
      return json(household);
    }),

    r("patch", "/api/households/:id/members/:userId", async (ctx) => {
      const household = ownerHousehold(ctx, ctx.params.id);
      const member = household.members.find((m) => m.user_id === ctx.params.userId) ?? notFound();
      const body = await bodyOf(ctx.request);
      if (body.role !== "owner" && body.role !== "member") invalid("role must be owner or member");
      const role = body.role as Role;
      if (role === "member" && member.role === "owner" && ownerCount(household) === 1) {
        fail(409, "last_owner", "A household needs at least one owner");
      }
      member.role = role;
      return json(household);
    }),

    r("delete", "/api/households/:id/members/:userId", (ctx) => {
      const household = householdOf(ctx, ctx.params.id);
      const isOwner = household.members.find((m) => m.user_id === ctx.viewer)?.role === "owner";
      if (ctx.params.userId !== ctx.viewer && !isOwner) notOwner();
      const member = household.members.find((m) => m.user_id === ctx.params.userId) ?? notFound();
      if (member.role === "owner" && ownerCount(household) === 1) {
        fail(409, "last_owner", "A household needs at least one owner");
      }
      household.members = household.members.filter((m) => m !== member);
      return noContent();
    }),

    // ---- budgets, personal inflation, deposits and the year review ----
    r("get", "/api/budgets", (ctx) => {
      scopeUsers(ctx);
      return json(budgetsView(ctx.db, ctx.viewer, ctx.url.searchParams.get("scope") ?? "me"));
    }),

    r("put", "/api/budgets", async (ctx) => {
      scopeUsers(ctx);
      const scope = ctx.url.searchParams.get("scope") ?? "me";
      if (!canEditBudgets(ctx.db, ctx.viewer, scope)) notOwner();
      const body = await bodyOf(ctx.request);
      const update: BudgetsUpdate = {
        total_cents: typeof body.total_cents === "number" ? body.total_cents : null,
        categories: Array.isArray(body.categories) ? (body.categories as BudgetsUpdate["categories"]) : [],
      };
      const problem = budgetProblem(ctx.db, ctx.viewer, scope, update);
      if (problem) fail(422, "invalid_request", problem.message, problem.keys ? { keys: problem.keys } : {});
      ctx.db.budgets[budgetOwner(scope, ctx.viewer)] = update;
      return json(budgetsView(ctx.db, ctx.viewer, scope));
    }),

    r("get", "/api/budgets/pace", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const p = ctx.url.searchParams;
      return json(budgetPace(ctx.db, ctx.viewer, users, p.get("scope") ?? "me", p.get("date") ?? ""));
    }),

    r("get", "/api/inflation", (ctx) => {
      scopeUsers(ctx);
      return json(ctx.db.inflation);
    }),

    r("get", "/api/deposits", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const p = ctx.url.searchParams;
      return json(deposits(ctx.db, users, p.get("from") ?? "", p.get("to") ?? ""));
    }),

    r("get", "/api/year-review", (ctx) => {
      const users = new Set(scopeUsers(ctx));
      const year = Number(ctx.url.searchParams.get("year"));
      if (!Number.isInteger(year) || year < 2000 || year > 9998) invalid("year is out of range");
      return json(yearReview(ctx.db, ctx.viewer, users, year));
    }),

    r("get", "/api/habits", (ctx) => {
      scopeUsers(ctx);
      const day = ctx.url.searchParams.get("date") ?? ctx.db.now.slice(0, 10);
      if (!isDay(day)) invalid("date must be a real date in range");
      return json(habitsFor(ctx.db, day));
    }),

    // ---- the user's own overview ----
    r("get", "/api/overview-layout", (ctx) => json(ctx.db.overviewLayouts?.[ctx.viewer] ?? null)),

    r("put", "/api/overview-layout", async (ctx) => {
      const body = await bodyOf(ctx.request);
      const widgets = body.widgets;
      if (body.version !== 1 || !Array.isArray(widgets) || widgets.length > 50) invalid("widgets: invalid layout");
      const ids = (widgets as { id?: unknown; visible?: unknown }[]).map((w) => {
        if (typeof w?.id !== "string" || !/^[a-z][a-z0-9-]{0,39}$/.test(w.id) || typeof w.visible !== "boolean") {
          return invalid("widgets: invalid widget");
        }
        return w.id;
      });
      if (new Set(ids).size !== ids.length) invalid("each widget may appear only once");
      const layout: OverviewLayout = {
        version: 1,
        widgets: (widgets as { id: string; visible: boolean }[]).map((w) => ({ id: w.id, visible: w.visible })),
      };
      ctx.db.overviewLayouts = { ...ctx.db.overviewLayouts, [ctx.viewer]: layout };
      return json(layout);
    }),

    r("delete", "/api/overview-layout", (ctx) => {
      const { [ctx.viewer]: _gone, ...rest } = ctx.db.overviewLayouts ?? {};
      ctx.db.overviewLayouts = rest;
      return new Response(null, { status: 204 });
    }),
  ];
}
