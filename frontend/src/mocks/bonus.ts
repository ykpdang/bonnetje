import type { RequestHandler } from "msw";
import type {
  DiscountKind,
  Line,
  Savings,
  SavingsProduct,
  SavingsTotals,
  StapleOffer,
  StapleOffers,
} from "../api/types";
import { amsterdamDay, isDay } from "../lib/periods";
import { countedLines, countedReceipts, type MockDb, type MockOffer } from "./db";
import { invalid, json, route, scopeUsers, type Ctx } from "./route";

/**
 * Bonus savings and offers on staples in the in-memory API.
 *
 * Savings come from the discounts on lines flagged B (Bonus) or BB (Bonus Box),
 * one discount per line, plus the db's extra discounts. Staples are products
 * bought on at least MIN_DAYS days of the last year; their offers come from
 * the db's offers by webshop id.
 */

const KINDS: DiscountKind[] = ["bonus", "bonus_box", "premium", "receipt", "other"];
const WINDOW_DAYS = 365;
const MIN_DAYS = 2;
const TOP_PRODUCTS = 10;

export const DEFAULT_OFFERS: Record<number, MockOffer> = {
  1002: { kind: "bonus", label: "25% korting", offer_title: "Alle AH kaas", mechanism: "PERCENTAGE", share: 0.25, now_cents: 449 },
  4002: { kind: "bonus", label: "2 voor 3.00", offer_title: "Coca-Cola", mechanism: "X_FOR_Y", share: 0.25, now_cents: null },
  2001: { kind: "premium", label: "10% korting", offer_title: "Bio Premium", mechanism: "PERCENTAGE", share: 0.1, now_cents: 224 },
  2002: { kind: "personal", label: "1+1 gratis", offer_title: null, mechanism: "X_PLUS_Y_FREE", share: 0.5, now_cents: null },
};

const dayOf = (iso: string, days: number) =>
  new Date(new Date(iso).getTime() + days * 86_400_000).toISOString().slice(0, 10);

/** The same day a year earlier; 29 February becomes the 28th. */
function yearBack(day: string): string {
  const year = String(Number(day.slice(0, 4)) - 1).padStart(4, "0");
  const rest = day.slice(5) === "02-29" ? "02-28" : day.slice(5);
  return `${year}-${rest}`;
}

const lineKind = (l: Line): DiscountKind | null =>
  l.discount_share_cents < 0 ? (l.discount_flag === "B" ? "bonus" : l.discount_flag === "BB" ? "bonus_box" : null) : null;

function totals(db: MockDb, users: Set<string>, from: string, to: string): { totals: SavingsTotals; lines: Line[] } {
  const inside = (iso: string) => {
    const day = amsterdamDay(iso);
    return day >= from && day <= to;
  };
  const saved = new Map<DiscountKind, number>(KINDS.map((k) => [k, 0]));
  const counts = new Map<DiscountKind, number>(KINDS.map((k) => [k, 0]));
  const add = (kind: DiscountKind, cents: number) => {
    saved.set(kind, saved.get(kind)! - cents);
    counts.set(kind, counts.get(kind)! + 1);
  };
  const lines = countedLines(db).filter((l) => users.has(l.user_id) && inside(l.purchased_at) && lineKind(l) !== null);
  for (const l of lines) add(lineKind(l)!, l.discount_share_cents);
  for (const d of db.extraDiscounts ?? []) {
    if (users.has(d.user_id) && inside(d.at)) add(d.kind, d.amount_cents);
  }
  const spent = countedReceipts(db)
    .filter((r) => users.has(r.user_id) && inside(r.purchased_at))
    .reduce((s, r) => s + r.total_cents, 0);
  return {
    totals: {
      period_from: from,
      period_to: to,
      saved_cents: [...saved.values()].reduce((a, b) => a + b, 0),
      spent_cents: spent,
      kinds: KINDS.map((kind) => ({ kind, saved_cents: saved.get(kind)!, count: counts.get(kind)! })),
    },
    lines,
  };
}

function topProducts(lines: Line[]): SavingsProduct[] {
  const byKey = new Map<string, SavingsProduct>();
  for (const l of lines) {
    const key = l.webshop_id !== null ? `w${l.webshop_id}` : `h${l.hq_id}`;
    const found = byKey.get(key) ?? {
      webshop_id: l.webshop_id,
      hq_id: l.hq_id,
      title: l.title ?? l.name,
      image_url: l.image_url,
      saved_cents: 0,
      times: 0,
    };
    found.saved_cents -= l.discount_share_cents;
    found.times += 1;
    byKey.set(key, found);
  }
  return [...byKey.values()]
    .sort((a, b) => b.saved_cents - a.saved_cents || a.title.localeCompare(b.title))
    .slice(0, TOP_PRODUCTS);
}

function savings(ctx: Ctx): Savings {
  const users = new Set(scopeUsers(ctx));
  const from = ctx.url.searchParams.get("from");
  const to = ctx.url.searchParams.get("to");
  if (!isDay(from) || !isDay(to) || from > to) return invalid("from and to must be real dates");
  const current = totals(ctx.db, users, from, to);
  const previous = totals(ctx.db, users, yearBack(from), yearBack(to));
  return { ...current.totals, products: topProducts(current.lines), previous_year: previous.totals };
}

function offers(ctx: Ctx): StapleOffers {
  const users = new Set(scopeUsers(ctx));
  const since = dayOf(ctx.db.now, -(WINDOW_DAYS - 1));
  const byProduct = new Map<number, Line[]>();
  for (const l of countedLines(ctx.db)) {
    if (!users.has(l.user_id) || l.webshop_id === null || amsterdamDay(l.purchased_at) < since) continue;
    byProduct.set(l.webshop_id, [...(byProduct.get(l.webshop_id) ?? []), l]);
  }
  const table = ctx.db.offers ?? DEFAULT_OFFERS;
  let staples = 0;
  const items: StapleOffer[] = [];
  for (const [webshopId, lines] of byProduct) {
    const days = new Set(lines.map((l) => amsterdamDay(l.purchased_at))).size;
    if (days < MIN_DAYS) continue;
    staples += 1;
    const offer = table[webshopId];
    if (!offer) continue;
    const last = [...lines].sort((a, b) => a.purchased_at.localeCompare(b.purchased_at)).at(-1)!;
    items.push({
      ...offer,
      webshop_id: webshopId,
      title: last.title ?? last.name,
      image_url: last.image_url,
      sales_unit_size: ctx.db.products.find((p) => p.webshop_id === webshopId)?.sales_unit_size ?? null,
      was_cents: last.shelf_price_cents,
      seen_at: ctx.db.now,
      days_bought: days,
    });
  }
  items.sort((a, b) => (b.share ?? -1) - (a.share ?? -1) || b.days_bought - a.days_bought || a.title.localeCompare(b.title));
  const offset = Number(ctx.url.searchParams.get("offset") ?? 0);
  const limit = Number(ctx.url.searchParams.get("limit") ?? 20);
  return { items: items.slice(offset, offset + limit), total: items.length, staples };
}

export function bonusHandlers(db: MockDb): RequestHandler[] {
  return [
    route(db, "get", "/api/savings", (ctx) => json(savings(ctx))),
    route(db, "get", "/api/offers", (ctx) => json(offers(ctx))),
  ];
}
