import type { Line, Receipt } from "../api/types";
import { formatPeriod } from "./format";
import {
  amsterdamDay,
  daysOf,
  previousPeriods,
  sameLastYear,
  shiftPeriod,
  type Period,
} from "./periods";

export type BucketKind = "group" | "ah" | "unknown" | "deposit" | "stamps" | "adjustment" | "category" | "product";

export interface Bucket {
  key: string;
  /** The raw name. Use bucketLabel for the translated text. */
  label: string;
  kind: BucketKind;
  rest: boolean;
  cents: number;
  lines: Line[];
  webshopId?: number;
}

export type Translate =(key: string, named?: Record<string, unknown>) => string;

/** The text to show for a bucket. */
export function bucketLabel(bucket: Pick<Bucket, "kind" | "label" | "rest">, t: Translate): string {
  switch (bucket.kind) {
    case "unknown":
      return t("category.unknown");
    case "deposit":
      return t("category.deposit");
    case "stamps":
      return t("category.stamps");
    case "adjustment":
      return t("category.adjustment");
    default:
      return bucket.rest ? t("category.rest", { name: bucket.label }) : bucket.label;
  }
}

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/**
 * The bar share of each listed amount: its part of the positive amounts listed,
 * so the shares add up to 1. Zero and negative amounts get no share (undefined)
 * and stay out of the denominator.
 */
export function listShares(cents: number[]): (number | undefined)[] {
  const positive = sum(cents.filter((c) => c > 0));
  return cents.map((c) => (c > 0 && positive > 0 ? c / positive : undefined));
}

/** The sum of the listed amounts that get no bar. */
export function unbarredCents(cents: number[]): number {
  return sum(cents.filter((c) => c <= 0));
}

/** Items whose purchase falls inside the period (Amsterdam days, inclusive). */
export function inPeriod<T extends { purchased_at: string }>(items: T[], p: Period): T[] {
  return items.filter((i) => {
    const day = amsterdamDay(i.purchased_at);
    return day >= p.start && day <= p.end;
  });
}

const LAST_KINDS: BucketKind[] = ["unknown", "deposit", "stamps", "adjustment"];

function sortBuckets(buckets: Bucket[]): Bucket[] {
  const rank = (b: Bucket) => {
    const i = LAST_KINDS.indexOf(b.kind);
    return i === -1 ? 0 : i + 1;
  };
  return buckets.sort((a, b) => rank(a) - rank(b) || b.cents - a.cents || a.key.localeCompare(b.key));
}

function special(kind: "deposit" | "stamps" | "adjustment", cents: number, lines: Line[]): Bucket {
  return { key: kind, label: "", kind, rest: false, cents, lines };
}

/**
 * The top-level categories. Together with the deposit, stamps and adjustment buckets
 * they add up to the receipt totals exactly.
 */
export function topBuckets(lines: Line[], receipts: Receipt[]): Bucket[] {
  const byKey = new Map<string, Bucket>();
  for (const l of lines) {
    let b = byKey.get(l.group.key);
    if (!b) {
      b = {
        key: l.group.key,
        label: l.group.name,
        kind: l.group.kind,
        rest: l.group.rest,
        cents: 0,
        lines: [],
      };
      byKey.set(l.group.key, b);
    }
    b.cents += l.net_cents;
    b.lines.push(l);
  }
  const buckets = [...byKey.values()];

  const net = sum(lines.map((l) => l.net_cents));
  const deposit = sum(lines.map((l) => l.deposit_cents));
  if (deposit !== 0) {
    buckets.push(special("deposit", deposit, lines.filter((l) => l.deposit_cents !== 0)));
  }
  const stamps = sum(receipts.map((r) => r.stamps_cents));
  if (stamps !== 0) buckets.push(special("stamps", stamps, []));
  const adjustment = sum(receipts.map((r) => r.total_cents)) - net - deposit - stamps;
  if (adjustment !== 0) buckets.push(special("adjustment", adjustment, []));
  return sortBuckets(buckets);
}

/**
 * Split lines by the category at `depth` of their drill path. Lines whose path
 * is shorter are grouped per product.
 */
export function drillBuckets(lines: Line[], depth: number): Bucket[] {
  const byKey = new Map<string, Bucket>();
  for (const l of lines) {
    const node = l.drill_path[depth];
    let key: string;
    let label: string;
    let kind: BucketKind;
    let webshopId: number | undefined;
    if (node) {
      key = `cat:${node.id}`;
      label = node.name;
      kind = "category";
    } else {
      webshopId = l.webshop_id ?? undefined;
      key = webshopId !== undefined ? `product:${webshopId}` : `name:${l.name}`;
      label = l.title ?? l.name;
      kind = "product";
    }
    let b = byKey.get(key);
    if (!b) {
      b = { key, label, kind, rest: false, cents: 0, lines: [], webshopId };
      byKey.set(key, b);
    }
    b.cents += l.net_cents;
    b.lines.push(l);
  }
  return sortBuckets([...byKey.values()]);
}

/** The total of the receipts bought inside the period. */
export function periodTotal(receipts: Receipt[], p: Period): number {
  return sum(inPeriod(receipts, p).map((r) => r.total_cents));
}

export interface Comparisons {
  previous: number | null;
  lastYear: number | null;
  avg6: number | null;
  avg12: number | null;
}

/**
 * How much the period differs from four bases, as a ratio of the base.
 *
 * A value is null when a base period starts before the first purchase day or
 * the base is 0. A range has no averages: it compares only with the same number
 * of days before it and the same dates last year.
 */
export function comparisons(receipts: Receipt[], p: Period, firstPurchaseAt: string | null): Comparisons {
  if (firstPurchaseAt === null) return { previous: null, lastYear: null, avg6: null, avg12: null };
  const first = amsterdamDay(firstPurchaseAt);
  const current = periodTotal(receipts, p);

  const ratio = (bases: Period[]): number | null => {
    if (bases.some((b) => b.start < first)) return null;
    const base = sum(bases.map((b) => periodTotal(receipts, b))) / bases.length;
    return base === 0 ? null : (current - base) / base;
  };

  return {
    previous: ratio([shiftPeriod(p, -1)]),
    lastYear: ratio([sameLastYear(p)]),
    avg6: p.kind === "range" ? null : ratio(previousPeriods(p, 6)),
    avg12: p.kind === "range" ? null : ratio(previousPeriods(p, 12)),
  };
}

/**
 * The running total of a value over the days of a period: entry i is the sum
 * of the receipts from the first day up to and including day i. Entries after
 * `until` (a `YYYY-MM-DD` day) are null, so a line stops at today.
 */
export function cumulativeByDay(
  receipts: Receipt[],
  p: Period,
  value: (r: Receipt) => number,
  until: string | null = null,
): (number | null)[] {
  const perDay = new Map<string, number>();
  for (const r of inPeriod(receipts, p)) {
    const day = amsterdamDay(r.purchased_at);
    perDay.set(day, (perDay.get(day) ?? 0) + value(r));
  }
  const out: (number | null)[] = [];
  let running = 0;
  for (const day of daysOf(p)) {
    running += perDay.get(day) ?? 0;
    out.push(until !== null && day > until ? null : running);
  }
  return out;
}

/**
 * The average of running totals of several periods, day by day, as long as
 * `length`. A period shorter than that keeps its last total.
 */
export function averageCumulative(series: (number | null)[][], length: number): number[] {
  return Array.from({ length }, (_, i) => {
    const values = series.map((s) => s[Math.min(i, s.length - 1)] ?? 0);
    return values.length ? sum(values) / values.length : 0;
  });
}

/** The change in net spending of one top-level bucket, or null when it was 0 before. */
export function bucketChange(currentLines: Line[], previousLines: Line[], key: string): number | null {
  const total = (ls: Line[]) => sum(ls.filter((l) => l.group.key === key).map((l) => l.net_cents));
  const before = total(previousLines);
  return before === 0 ? null : (total(currentLines) - before) / before;
}

export interface StackedSeries {
  key: string;
  /** Raw name; the key "other" stands for the combined rest. */
  label: string;
  kind: BucketKind;
  rest: boolean;
  values: number[];
}

/**
 * Spending per period for the top N categories, with the other categories
 * combined as "other".
 *
 * Deposit, stamps and adjustment follow as series of their own, as in the
 * category list, so each bar adds up to the receipt totals of its period.
 * A special series that is zero in every period is left out.
 */
export function stackedSeries(
  lines: Line[],
  receipts: Receipt[],
  periods: Period[],
  topN = 5,
): { labels: string[]; series: StackedSeries[] } {
  interface Entry extends StackedSeries {
    total: number;
  }
  const byKey = new Map<string, Entry>();
  const zeros = () => periods.map(() => 0);
  const deposit = zeros();
  const stamps = zeros();
  const adjustment = zeros();

  periods.forEach((p, i) => {
    let net = 0;
    for (const l of inPeriod(lines, p)) {
      const g = l.group;
      let e = byKey.get(g.key);
      if (!e) {
        e = { key: g.key, label: g.name, kind: g.kind, rest: g.rest, values: zeros(), total: 0 };
        byKey.set(g.key, e);
      }
      e.values[i] += l.net_cents;
      e.total += l.net_cents;
      net += l.net_cents;
      deposit[i] += l.deposit_cents;
    }
    const inside = inPeriod(receipts, p);
    stamps[i] = sum(inside.map((r) => r.stamps_cents));
    adjustment[i] = sum(inside.map((r) => r.total_cents)) - net - deposit[i] - stamps[i];
  });

  const ranked = [...byKey.values()].sort((a, b) => b.total - a.total || a.key.localeCompare(b.key));
  const series: StackedSeries[] = ranked.slice(0, topN).map(({ total: _total, ...s }) => s);
  const rest = ranked.slice(topN);
  if (rest.length > 0) {
    series.push({
      key: "other",
      label: "other",
      kind: "category",
      rest: false,
      values: periods.map((_, i) => sum(rest.map((e) => e.values[i]))),
    });
  }
  const specials = [
    ["deposit", deposit],
    ["stamps", stamps],
    ["adjustment", adjustment],
  ] as const;
  for (const [kind, values] of specials) {
    if (values.some((v) => v !== 0)) series.push({ key: kind, label: "", kind, rest: false, values });
  }
  return { labels: periods.map(formatPeriod), series };
}
