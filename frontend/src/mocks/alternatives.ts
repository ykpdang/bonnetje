import type { RequestHandler } from "msw";
import type {
  BasketLine,
  CatalogueStatus,
  CheaperItem,
  HealthierItem,
  Line,
  OfferedProduct,
  PriceBasis,
  UncoveredLine,
} from "../api/types";
import { amsterdamDay, isDay, periodFor } from "../lib/periods";
import { countedLines, type MockDb } from "./db";
import { invalid, json, noContent, route, scopeUsers, type Ctx } from "./route";
import { inViewerStore } from "./stores";

const WINDOW_DAYS = 365;
/** Days a product must be bought on to count as regular. */
const MIN_DAYS = 2;
const GRADES = "ABCDE";
/** Today's prices against those on the receipts. */
const PRICE_RISE = 1.08;

export const DEFAULT_CATALOGUE: CatalogueStatus = {
  enabled: true,
  products: 46012,
  gone: 310,
  crawl: {
    started_at: "2026-11-20T02:00:00Z",
    finished_at: "2026-11-21T03:10:00Z",
    requests: 2410,
    products: 46012,
    categories_left: 0,
    last_run_at: "2026-11-21T03:10:00Z",
    last_error: null,
    failed: [],
  },
};

const dayOf = (iso: string, days: number) =>
  new Date(new Date(iso).getTime() + days * 86_400_000).toISOString().slice(0, 10);

/** The price basis of a product's lines and its price on it, from the newest line. */
function basisOf(last: Line): { basis: PriceBasis; price: number } {
  if (last.price_unit && last.price_per_unit_cents !== null) return { basis: last.price_unit, price: last.price_per_unit_cents };
  return { basis: "item", price: last.shelf_price_cents ?? Math.round(last.amount_cents / Math.max(1, last.quantity)) };
}

function offered(db: MockDb, last: Line, priceCents: number, basis: PriceBasis): OfferedProduct {
  const product = db.products.find((p) => p.webshop_id === last.webshop_id);
  return {
    webshop_id: last.webshop_id!,
    title: last.title ?? last.name,
    brand: product?.brand ?? null,
    sales_unit_size: product?.sales_unit_size ?? null,
    image_url: last.image_url,
    nutri_score: db.productExtras?.[last.webshop_id!]?.facts?.nutri_score ?? (last.webshop_id! % 2 ? "D" : "B"),
    shelf_cents: basis === "item" ? priceCents : last.shelf_price_cents,
    unit_price_cents: basis === "item" ? null : priceCents,
    unit_price_unit: basis === "item" ? null : basis,
    price_seen_at: db.now,
  };
}

/** A made-up catalogue product next to a regular one. */
function synthetic(base: OfferedProduct, n: number, title: string, priceCents: number, grade: string | null): OfferedProduct {
  const byUnit = base.unit_price_unit !== null;
  return {
    ...base,
    webshop_id: 800000 + base.webshop_id * 10 + n,
    title,
    brand: title.split(" ")[0],
    nutri_score: grade,
    shelf_cents: byUnit ? base.shelf_cents : priceCents,
    unit_price_cents: byUnit ? priceCents : null,
  };
}

const plainName = (title: string) => title.replace(/^AH\s+/, "");

interface Regular {
  last: Line;
  lines: Line[];
  product: OfferedProduct;
  basis: PriceBasis;
  price: number;
  yearlyAmount: number;
  yearlySpend: number;
}

/** The scope's products bought on at least MIN_DAYS days of the window, most spent first. */
function regulars(ctx: Ctx): Regular[] {
  const users = new Set(scopeUsers(ctx));
  const from = dayOf(ctx.db.now, -(WINDOW_DAYS - 1));
  const byProduct = new Map<number, Line[]>();
  for (const l of countedLines(ctx.db)) {
    if (!users.has(l.user_id) || l.webshop_id === null || amsterdamDay(l.purchased_at) < from) continue;
    byProduct.set(l.webshop_id, [...(byProduct.get(l.webshop_id) ?? []), l]);
  }
  const out: Regular[] = [];
  for (const lines of byProduct.values()) {
    if (new Set(lines.map((l) => amsterdamDay(l.purchased_at))).size < MIN_DAYS) continue;
    const last = [...lines].sort((a, b) => a.purchased_at.localeCompare(b.purchased_at)).at(-1)!;
    const { basis, price } = basisOf(last);
    const amount = lines.reduce((s, l) => s + (basis === "item" ? l.quantity : (l.weight_amount ?? l.quantity)), 0);
    out.push({
      last,
      lines,
      product: offered(ctx.db, last, price, basis),
      basis,
      price,
      yearlyAmount: amount,
      yearlySpend: lines.reduce((s, l) => s + l.net_cents, 0),
    });
  }
  return out.sort((a, b) => b.yearlySpend - a.yearlySpend);
}

function page<T>(ctx: Ctx, items: T[]): T[] {
  const offset = Number(ctx.url.searchParams.get("offset") ?? 0);
  const limit = Number(ctx.url.searchParams.get("limit") ?? 20);
  return items.slice(offset, offset + limit);
}

const categoryOf = (r: Regular) => r.last.category_path.at(-1)?.name ?? null;

/** Whether the viewer hid alternative as a suggestion for product. */
function hiddenFor(ctx: Ctx, product: number, alternative: number): boolean {
  return (ctx.db.hiddenAlternatives ?? []).some(
    (h) => h.user_id === ctx.viewer && h.webshop_id === product && h.alternative_webshop_id === alternative,
  );
}

/**
 * Split ranked alternatives in the same kind of product and the rest of the
 * category; the rest are those marked `other`. Hidden ones are left out. Each
 * is marked with whether the viewer's store carries it, and those it does not
 * carry go last.
 */
function split<A extends { product: OfferedProduct; other?: boolean }>(ctx: Ctx, r: Regular, ranked: A[]) {
  const shown = ranked
    .filter((a) => !hiddenFor(ctx, r.product.webshop_id, a.product.webshop_id))
    .map((a) => ({ ...a, in_store: inViewerStore(ctx.db, ctx.viewer, a.product.webshop_id) }))
    .sort((a, b) => Number(a.in_store === false) - Number(b.in_store === false));
  const strip = ({ other: _, ...rest }: A & { in_store: boolean | null }) => rest;
  const others = shown.filter((a) => a.other).map(strip);
  return {
    category: categoryOf(r),
    alternatives: shown.filter((a) => !a.other).map(strip).slice(0, 3),
    others: others.slice(0, 10),
    others_total: others.length,
    similar_pending: false,
  };
}

function cheaper(ctx: Ctx): CheaperItem[] {
  const all = regulars(ctx);
  return all
    .filter((r) => r.product.webshop_id % 3 !== 2)
    .map((r) => {
      const known = all.find(
        (o) => o !== r && o.basis === r.basis && o.price < r.price * 0.9 && o.last.category_path[0]?.id === r.last.category_path[0]?.id,
      );
      const name = plainName(r.product.title);
      const options = [
        { product: synthetic(r.product, 1, `AH Basic ${name}`, Math.round(r.price * 0.7), null), known: false },
        ...(known ? [{ product: known.product, known: true, other: true }] : []),
        { product: synthetic(r.product, 2, `Huismerk ${name}`, Math.round(r.price * 0.85), null), known: false },
        { product: synthetic(r.product, 6, `AH Mix ${categoryOf(r) ?? name}`, Math.round(r.price * 0.6), null), known: false, other: true },
      ];
      const ranked = options
        .map((o) => {
          const price = o.product.unit_price_cents ?? o.product.shelf_cents ?? 0;
          return { ...o, price_cents: price, yearly_saving_cents: Math.round((r.price - price) * r.yearlyAmount) };
        })
        .sort((a, b) => b.yearly_saving_cents - a.yearly_saving_cents);
      return {
        product: r.product,
        basis: r.basis,
        price_cents: r.price,
        yearly_amount: r.yearlyAmount,
        yearly_spend_cents: r.yearlySpend,
        ...split(ctx, r, ranked),
      };
    })
    .filter((item) => item.alternatives.length > 0 || item.others_total > 0)
    .sort(
      (a, b) =>
        Number(b.alternatives.length > 0) - Number(a.alternatives.length > 0) ||
        (b.alternatives[0] ?? b.others[0]).yearly_saving_cents - (a.alternatives[0] ?? a.others[0]).yearly_saving_cents,
    );
}

function healthier(ctx: Ctx, tolerance: number): HealthierItem[] {
  return regulars(ctx)
    .filter((r) => r.product.nutri_score !== null && GRADES.indexOf(r.product.nutri_score) >= 2)
    .map((r) => {
      const grade = GRADES.indexOf(r.product.nutri_score!);
      const name = plainName(r.product.title);
      const ranked = [
        { n: 3, change: -0.03, step: 2, title: `${name} light`, other: false },
        { n: 4, change: 0.06, step: 1, title: `${name} light`, other: false },
        { n: 5, change: 0.18, step: 3, title: `${name} light`, other: false },
        { n: 7, change: -0.1, step: 1, title: `AH Mix ${categoryOf(r) ?? name}`, other: true },
      ]
        .filter((o) => o.change <= tolerance && grade - o.step >= 0)
        .map((o) => {
          const price = Math.round(r.price * (1 + o.change));
          const better = GRADES[grade - o.step];
          return {
            product: synthetic(r.product, o.n, o.title, price, better),
            known: false,
            price_cents: price,
            price_change: o.change,
            grades_better: o.step,
            other: o.other,
          };
        })
        .sort((a, b) => b.grades_better - a.grades_better);
      return { product: r.product, basis: r.basis, price_cents: r.price, yearly_spend_cents: r.yearlySpend, ...split(ctx, r, ranked) };
    })
    .filter((item) => item.alternatives.length > 0 || item.others_total > 0)
    .sort((a, b) => Number(b.alternatives.length > 0) - Number(a.alternatives.length > 0));
}

/** Hide a suggestion for the viewer, with the titles the viewer's own lists show. */
function hide(ctx: Ctx, product: number, alternative: number) {
  const hidden = (ctx.db.hiddenAlternatives ??= []);
  if (hidden.some((h) => h.user_id === ctx.viewer && h.webshop_id === product && h.alternative_webshop_id === alternative)) return;
  const own = { ...ctx, url: new URL("http://mock/?scope=me") };
  const items = [...cheaper(own), ...healthier(own, 1)];
  const item = items.find((i) => i.product.webshop_id === product);
  const alt = items
    .flatMap((i) => [...i.alternatives, ...i.others])
    .find((a) => a.product.webshop_id === alternative);
  hidden.push({
    user_id: ctx.viewer,
    webshop_id: product,
    title: item?.product.title ?? null,
    alternative_webshop_id: alternative,
    alternative_title: alt?.product.title ?? null,
    alternative_image_url: alt?.product.image_url ?? null,
    hidden_at: new Date(Date.parse(ctx.db.now) + hidden.length).toISOString(),
  });
}

/** A past period's basket at today's prices: every product a fixed share dearer, one product unpriced. */
function basketNow(ctx: Ctx) {
  const p = ctx.url.searchParams;
  const period = p.get("period");
  const day = p.get("date");
  if (period !== "month" && period !== "year") return invalid("period: Input should be 'month' or 'year'");
  if (!isDay(day)) return invalid("date must be a real date in range");
  const range = periodFor(period, day);
  const users = new Set(scopeUsers(ctx));
  const lines = countedLines(ctx.db).filter((l) => {
    const d = amsterdamDay(l.purchased_at);
    return users.has(l.user_id) && d >= range.start && d <= range.end;
  });
  const byKey = new Map<string, Line[]>();
  for (const l of lines) {
    const key = l.webshop_id === null ? `h${l.hq_id}` : `w${l.webshop_id}`;
    byKey.set(key, [...(byKey.get(key) ?? []), l]);
  }
  const priced: BasketLine[] = [];
  const uncovered: UncoveredLine[] = [];
  for (const group of byKey.values()) {
    const first = group[0];
    const paid = group.reduce((s, l) => s + l.amount_cents, 0);
    if (first.webshop_id === null || first.webshop_id % 7 === 1) {
      uncovered.push({
        webshop_id: first.webshop_id,
        hq_id: first.hq_id,
        title: first.title,
        name: first.name,
        paid_cents: paid,
        reason: first.webshop_id === null ? "unknown_product" : "no_price",
      });
      continue;
    }
    const now = Math.round(paid * PRICE_RISE);
    const weighed = group.some((l) => l.weight_amount !== null);
    priced.push({
      webshop_id: first.webshop_id,
      hq_id: first.hq_id,
      title: first.title ?? first.name,
      image_url: first.image_url,
      quantity: group.reduce((s, l) => s + l.quantity, 0),
      weight_kg: weighed ? group.reduce((s, l) => s + (l.weight_amount ?? 0), 0) : null,
      paid_cents: paid,
      now_cents: now,
      difference_cents: now - paid,
      priced_by: weighed ? "kg" : "item",
      price_seen_at: ctx.db.now,
    });
  }
  priced.sort((a, b) => b.paid_cents - a.paid_cents);
  uncovered.sort((a, b) => b.paid_cents - a.paid_cents);
  const paid = priced.reduce((s, l) => s + l.paid_cents, 0);
  const now = priced.reduce((s, l) => s + l.now_cents, 0);
  const missing = uncovered.reduce((s, l) => s + l.paid_cents, 0);
  return {
    period_from: range.start,
    period_to: range.end,
    paid_cents: paid,
    now_cents: now,
    difference_cents: now - paid,
    change: paid > 0 ? now / paid - 1 : null,
    coverage: paid + missing > 0 ? paid / (paid + missing) : null,
    uncovered_paid_cents: missing,
    lines: page(ctx, priced),
    lines_total: priced.length,
    uncovered,
  };
}

/**
 * Handlers for the alternatives, the basket at today's prices and the catalogue.
 *
 * :return: the handlers, over the lines of `db`.
 */
export function alternativeHandlers(db: MockDb): RequestHandler[] {
  const window = (ctx: Ctx) => ({ window_from: dayOf(ctx.db.now, -(WINDOW_DAYS - 1)), window_to: ctx.db.now.slice(0, 10) });
  return [
    route(db, "get", "/api/catalogue", ({ db }) => json(db.catalogue ?? DEFAULT_CATALOGUE)),

    route(db, "get", "/api/alternatives/cheaper", (ctx) => {
      const items = cheaper(ctx);
      const saving = items.reduce((s, i) => s + (i.alternatives[0]?.yearly_saving_cents ?? 0), 0);
      return json({ items: page(ctx, items), total: items.length, yearly_saving_cents: saving, ...window(ctx) });
    }),

    route(db, "get", "/api/alternatives/hidden", ({ db, viewer }) =>
      json(
        (db.hiddenAlternatives ?? [])
          .filter((h) => h.user_id === viewer)
          .sort((a, b) => b.hidden_at.localeCompare(a.hidden_at))
          .map(({ user_id: _, ...h }) => h),
      ),
    ),

    route(db, "put", "/api/alternatives/hidden/:product/:alternative", (ctx) => {
      const product = Number(ctx.params.product);
      const alternative = Number(ctx.params.alternative);
      if (product === alternative) invalid("a product is not its own alternative");
      hide(ctx, product, alternative);
      return noContent();
    }),

    route(db, "delete", "/api/alternatives/hidden/:product/:alternative", ({ db, viewer, params }) => {
      db.hiddenAlternatives = (db.hiddenAlternatives ?? []).filter(
        (h) =>
          !(h.user_id === viewer && h.webshop_id === Number(params.product) && h.alternative_webshop_id === Number(params.alternative)),
      );
      return noContent();
    }),

    route(db, "get", "/api/alternatives/healthier", (ctx) => {
      const tolerance = Number(ctx.url.searchParams.get("tolerance") ?? 0.1);
      if (!(tolerance >= 0 && tolerance <= 1)) invalid("tolerance: out of range");
      const items = healthier(ctx, tolerance);
      return json({ items: page(ctx, items), total: items.length, tolerance, ...window(ctx) });
    }),

    route(db, "get", "/api/basket-now", (ctx) => json(basketNow(ctx))),
  ];
}
