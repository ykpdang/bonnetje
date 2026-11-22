import type {
  BudgetPace,
  Budgets,
  BudgetsUpdate,
  Deposits,
  Habits,
  Line,
  Receipt,
  YearProduct,
  YearReview,
  YearTotals,
} from "../api/types";
import { amsterdamDay, daysIn, periodFor } from "../lib/periods";
import { countedLines, countedReceipts, type MockDb } from "./db";
import { resolveLine } from "./resolve";

/**
 * Budgets, pace, deposits and the year review of the in-memory API.
 *
 * The pace is always projected linearly here, and the year review has no price rises;
 * the backend does both from more history.
 */

const MIN_SHARE = 0.1;
const TOP = 10;

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/** The key a scope's budgets are stored under. */
export const budgetOwner = (scope: string, viewer: string) => (scope === "me" ? `me:${viewer}` : scope);

export function canEditBudgets(db: MockDb, viewer: string, scope: string): boolean {
  if (scope === "me") return true;
  const household = db.households.find((h) => `household:${h.id}` === scope);
  return household?.members.find((m) => m.user_id === viewer)?.role === "owner";
}

function categoryName(db: MockDb, viewer: string, key: string): string | null {
  if (key.startsWith("ah:")) return db.taxonomy.find((n) => n.id === Number(key.slice(3)))?.name ?? null;
  return db.groups.find((g) => g.user_id === viewer && `group:${g.id}` === key)?.name ?? null;
}

const storedBudgets = (db: MockDb, viewer: string, scope: string): BudgetsUpdate =>
  db.budgets[budgetOwner(scope, viewer)] ?? { total_cents: null, categories: [] };

export function budgetsView(db: MockDb, viewer: string, scope: string): Budgets {
  const stored = storedBudgets(db, viewer, scope);
  return {
    can_edit: canEditBudgets(db, viewer, scope),
    total_cents: stored.total_cents,
    categories: stored.categories.map((c) => ({ ...c, name: categoryName(db, viewer, c.key) })),
  };
}

/** Why a budget change is refused, with the refused keys when that is the reason, or null when it is fine. */
export function budgetProblem(
  db: MockDb,
  viewer: string,
  scope: string,
  body: BudgetsUpdate,
): { message: string; keys?: string[] } | null {
  const keys = body.categories.map((c) => c.key);
  if (new Set(keys).size !== keys.length) return { message: "each category may have only one budget" };
  const amounts = [...(body.total_cents === null ? [] : [body.total_cents]), ...body.categories.map((c) => c.amount_cents)];
  if (amounts.some((a) => !Number.isInteger(a) || a < 1)) return { message: "amounts must be whole cents above 0" };
  const allowed = (key: string): boolean => {
    if (key.startsWith("ah:")) {
      const node = db.taxonomy.find((n) => n.id === Number(key.slice(3)));
      return !!node && node.parent_id === null;
    }
    if (key.startsWith("group:")) return scope === "me" && categoryName(db, viewer, key) !== null;
    return false;
  };
  const unknown = keys.filter((key) => !allowed(key));
  if (unknown.length) {
    return { message: "A budget needs a top-level AH category or one of your own groups", keys: unknown };
  }
  return null;
}

export function budgetPace(db: MockDb, viewer: string, users: Set<string>, scope: string, date: string): BudgetPace {
  const month = periodFor("month", date);
  const today = amsterdamDay(db.now);
  const asOf = today < month.start ? null : today < month.end ? today : month.end;
  const counts = (iso: string) => {
    const day = amsterdamDay(iso);
    return asOf !== null && day >= month.start && day <= asOf;
  };
  const spent = sum(countedReceipts(db).filter((r) => users.has(r.user_id) && counts(r.purchased_at)).map((r) => r.total_cents));
  let share: number | null = null;
  let method: BudgetPace["method"] = null;
  if (asOf !== null) {
    share = asOf === month.end ? 1 : Number(asOf.slice(8)) / daysIn(month);
    method = asOf === month.end ? "complete" : "linear";
  }
  const project = (cents: number) =>
    method === "complete" ? cents : share === null || share < MIN_SHARE ? null : Math.round(cents / share);
  const lines = countedLines(db)
    .filter((l) => users.has(l.user_id) && counts(l.purchased_at))
    .map((l) => ({ ...l, ...resolveLine(db, viewer, l) }));
  const spentIn = (key: string) =>
    sum(
      lines
        .filter((l) => (key.startsWith("ah:") ? l.category_path[0]?.id === Number(key.slice(3)) : l.group.key === key))
        .map((l) => l.net_cents),
    );
  const stored = storedBudgets(db, viewer, scope);
  return {
    month_start: month.start,
    month_end: month.end,
    as_of: asOf,
    spent_cents: spent,
    projected_cents: project(spent),
    method,
    share,
    budget_cents: stored.total_cents,
    categories: stored.categories.map((c) => {
      const cents = spentIn(c.key);
      return {
        key: c.key,
        name: categoryName(db, viewer, c.key),
        budget_cents: c.amount_cents,
        spent_cents: cents,
        projected_cents: project(cents),
      };
    }),
  };
}

export function deposits(db: MockDb, users: Set<string>, from: string, to: string): Deposits {
  const inDays = (iso: string, start: string) => {
    const day = amsterdamDay(iso);
    return day >= start && day <= to;
  };
  const paidFrom = (start: string) =>
    sum(countedLines(db).filter((l) => users.has(l.user_id) && inDays(l.purchased_at, start)).map((l) => l.deposit_cents));
  const returnedFrom = (start: string) =>
    sum(db.depositReturns.filter((r) => users.has(r.user_id) && inDays(r.at, start)).map((r) => r.cents));
  const since = db.depositTrackedSince;
  return {
    paid_cents: paidFrom(from),
    returned_cents: returnedFrom(from),
    balance_cents: since !== null && since <= to ? paidFrom(since) - returnedFrom(since) : null,
    tracked_since: since,
  };
}

function totals(receipts: Receipt[]): YearTotals {
  const total = sum(receipts.map((r) => r.total_cents));
  return {
    total_cents: total,
    receipt_count: receipts.length,
    average_receipt_cents: receipts.length ? Math.round(total / receipts.length) : null,
    bonus_cents: -sum(receipts.map((r) => r.discount_total_cents)),
  };
}

const HOUR = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: "Europe/Amsterdam" });

export function yearReview(db: MockDb, viewer: string, users: Set<string>, year: number): YearReview {
  const inYear = (iso: string, y: number) => amsterdamDay(iso).startsWith(`${y}-`);
  const receipts = countedReceipts(db).filter((r) => users.has(r.user_id) && inYear(r.purchased_at, year));
  const previous = countedReceipts(db).filter((r) => users.has(r.user_id) && inYear(r.purchased_at, year - 1));
  const lines: Line[] = countedLines(db)
    .filter((l) => users.has(l.user_id) && inYear(l.purchased_at, year))
    .sort((a, b) => a.purchased_at.localeCompare(b.purchased_at))
    .map((l) => ({ ...l, ...resolveLine(db, viewer, l) }));
  const months = Array<number>(12).fill(0);
  const weekdays = Array<number>(7).fill(0);
  const hours = Array<number>(24).fill(0);
  for (const r of receipts) {
    const day = amsterdamDay(r.purchased_at);
    months[Number(day.slice(5, 7)) - 1] += r.total_cents;
    weekdays[(new Date(`${day}T12:00:00Z`).getUTCDay() + 6) % 7] += 1;
    hours[Number(HOUR.format(new Date(r.purchased_at)))] += 1;
  }
  const products = new Map<string, YearProduct & { receipts: Set<number> }>();
  for (const l of lines) {
    const key = l.webshop_id !== null ? `w:${l.webshop_id}` : `h:${l.hq_id}`;
    const row = products.get(key) ?? {
      webshop_id: l.webshop_id,
      hq_id: l.hq_id,
      title: "",
      spent_cents: 0,
      times_bought: 0,
      receipts: new Set<number>(),
    };
    row.title = l.title ?? l.name;
    row.spent_cents += l.net_cents;
    row.receipts.add(l.receipt_id);
    row.times_bought = row.receipts.size;
    products.set(key, row);
  }
  const rows = [...products.values()].map(({ receipts: _r, ...p }) => p);
  const categories = new Map<string, { group: Line["group"]; cents: number }>();
  for (const l of lines) {
    const c = categories.get(l.group.key) ?? { group: l.group, cents: 0 };
    c.cents += l.net_cents;
    categories.set(l.group.key, c);
  }
  return {
    year,
    ...totals(receipts),
    stamps_cents: sum(receipts.map((r) => r.stamps_cents)),
    deposit_paid_cents: sum(lines.map((l) => l.deposit_cents)),
    deposit_returned_cents:
      db.depositTrackedSince === null
        ? null
        : sum(db.depositReturns.filter((r) => users.has(r.user_id) && inYear(r.at, year)).map((r) => r.cents)),
    months,
    weekdays,
    hours,
    top_by_spend: [...rows].sort((a, b) => b.spent_cents - a.spent_cents || a.title.localeCompare(b.title)).slice(0, TOP),
    top_by_count: [...rows]
      .sort((a, b) => b.times_bought - a.times_bought || b.spent_cents - a.spent_cents || a.title.localeCompare(b.title))
      .slice(0, TOP),
    categories: [...categories.values()].sort((a, b) => b.cents - a.cents).slice(0, TOP),
    price_rises: [],
    previous: previous.length ? totals(previous) : null,
  };
}

/** The habits the mock answers with when the db sets none: one of each, from the fixture products. */
export const DEFAULT_HABITS: Habits = {
  window_from: "2025-11-22",
  window_to: "2026-11-21",
  trips: 212,
  big_shop_cents: 5200,
  small_trip_cents: 1500,
  follow_up_hours: 36,
  staples: [
    {
      key: "category:111",
      name: "Halfvolle melk",
      webshop_id: 1001,
      title: "AH Halfvolle melk",
      trips: 58,
      units: 58,
      single_share: 1,
      days_apart: 5,
      big_shop_trips: 16,
      small_trips: 11,
    },
  ],
  follow_ups: {
    big_shops: 42,
    followed: 16,
    share: 16 / 42,
    other_share: 0.62,
    average_cents: 2343,
    items: [{ key: "category:111", name: "Halfvolle melk", webshop_id: 1001, title: "AH Halfvolle melk", trips: 4 }],
  },
  rhythm: {
    big_shops: 42,
    big_shop_weekday: 6,
    big_shop_day_count: 21,
    now: { start: "2026-08-23", end: "2026-11-21", trips_per_week: 3.85, days_per_week: 3.46, spend_per_week_cents: 9640 },
    year_before: { start: "2025-08-24", end: "2025-11-22", trips_per_week: 4.38, days_per_week: 4, spend_per_week_cents: 10500 },
  },
  small_trips: {
    trips: 64,
    share_of_trips: 0.3,
    per_week: 1.23,
    spent_cents: 60300,
    share_of_spend: 0.097,
    average_cents: 942,
    treat_share: 0.243,
  },
};

/** The answer of GET /api/habits: the db's habits, for the year up to `day` (today when later). */
export function habitsFor(db: MockDb, day: string): Habits {
  const today = db.now.slice(0, 10);
  const end = day < today ? day : today;
  const from = new Date(Date.parse(`${end}T12:00:00Z`) - 364 * 86_400_000).toISOString().slice(0, 10);
  return { ...(db.habits ?? DEFAULT_HABITS), window_from: from, window_to: end };
}
