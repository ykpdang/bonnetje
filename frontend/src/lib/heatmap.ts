import { addDays, addWeeks, format, startOfISOWeek } from "date-fns";
import type { Receipt } from "../api/types";
import { amsterdamDay, parseDay } from "./periods";

/** How dark a day is drawn: 0 for no spending, 1 to 4 from little to the most. */
export type HeatLevel = 0 | 1 | 2 | 3 | 4;

/** The number of week columns in a "last twelve months" heatmap. */
export const HEAT_WEEKS = 53;

/** One square of the heatmap. */
export interface HeatDay {
  /** `YYYY-MM-DD` */
  day: string;
  cents: number;
  receipts: number;
  level: HeatLevel;
}

/** A week column, Monday first. A day outside the shown days is null. */
export type HeatWeek = (HeatDay | null)[];

const toDay = (date: Date) => format(date, "yyyy-MM-dd");

/** The total and the number of receipts of each Amsterdam day that has receipts. */
export function dailyTotals(receipts: Receipt[]): Map<string, { cents: number; receipts: number }> {
  const out = new Map<string, { cents: number; receipts: number }>();
  for (const r of receipts) {
    const day = amsterdamDay(r.purchased_at);
    const entry = out.get(day) ?? { cents: 0, receipts: 0 };
    entry.cents += r.total_cents;
    entry.receipts += 1;
    out.set(day, entry);
  }
  return out;
}

/**
 * A function from a day's total to its level, by where the total ranks among
 * the days that had spending: the lowest quarter is level 1 and the highest
 * quarter level 4. Ranking rather than scaling to the biggest day keeps one
 * huge shop from turning every other day pale. Days with the same total share
 * a level. A total of 0 or less is level 0.
 */
export function heatLevels(totals: number[]): (cents: number) => HeatLevel {
  const positive = totals.filter((c) => c > 0).sort((a, b) => a - b);
  return (cents) => {
    if (cents <= 0 || positive.length === 0) return 0;
    // The share of spending days with this total or less, in (0, 1].
    let atMost = 0;
    while (atMost < positive.length && positive[atMost] <= cents) atMost++;
    return Math.max(1, Math.ceil((4 * atMost) / positive.length)) as HeatLevel;
  };
}

/**
 * The days from `from` to `to` (both `YYYY-MM-DD`, inclusive) as week columns
 * from Monday to Sunday, with each day's spending and level. Days of the first
 * and last week outside the range are null.
 */
export function heatWeeks(
  from: string,
  to: string,
  totals: Map<string, { cents: number; receipts: number }>,
): HeatWeek[] {
  const inRange = [...totals].filter(([day]) => day >= from && day <= to);
  const levelOf = heatLevels(inRange.map(([, t]) => t.cents));
  const weeks: HeatWeek[] = [];
  let monday = startOfISOWeek(parseDay(from));
  while (toDay(monday) <= to) {
    const week: HeatWeek = [];
    for (let i = 0; i < 7; i++) {
      const day = toDay(addDays(monday, i));
      if (day < from || day > to) {
        week.push(null);
        continue;
      }
      const t = totals.get(day) ?? { cents: 0, receipts: 0 };
      week.push({ day, cents: t.cents, receipts: t.receipts, level: levelOf(t.cents) });
    }
    weeks.push(week);
    monday = addWeeks(monday, 1);
  }
  return weeks;
}

/** The first day of a "last twelve months" heatmap that ends on `end`: the Monday 52 weeks before end's week. */
export function lastYearStart(end: string): string {
  return toDay(addWeeks(startOfISOWeek(parseDay(end)), -(HEAT_WEEKS - 1)));
}
