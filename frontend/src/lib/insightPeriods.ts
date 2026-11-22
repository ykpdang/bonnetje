import type { RouteLocationRaw } from "vue-router";
import { periodQuery } from "../composables/useScope";
import type { Translate } from "./aggregate";
import { lastYearStart } from "./heatmap";
import { monthOfWeek, type Period } from "./periods";

/** Which day, month or year each insight panel shows for the period picked. */

/** The month whose budget is shown: the month itself, or the month a week belongs to; none for a year or range. */
export const budgetMonthOf = (p: Period): Period | null =>
  p.kind === "month" ? p : p.kind === "week" ? monthOfWeek(p) : null;

/** Personal inflation is worked out for months and years. */
export const inflationKindOf = (p: Period): "month" | "year" | null =>
  p.kind === "month" || p.kind === "year" ? p.kind : null;

/** The last day of the period that has happened: its end, today while it runs, its start when it lies ahead. */
export function lastDayOf(p: Period, today: string): string {
  if (p.end < today) return p.end;
  return today < p.start ? p.start : today;
}

/** The year whose review is shown: the year of the period's last day so far. */
export const yearOf = (p: Period, today: string) => Number(lastDayOf(p, today).slice(0, 4));

/** The days of the heatmap: a year itself, else the 53 weeks up to the period's end or today. */
export function heatmapOf(p: Period, today: string, t: Translate) {
  if (p.kind === "year") {
    const year = Number(p.start.slice(0, 4));
    return { from: p.start, to: p.end, year, title: t("overview.heatmapYear", { year }) };
  }
  const end = p.end < today ? p.end : today;
  return { from: lastYearStart(end), to: end, year: undefined, title: t("heatmap.recentTitle") };
}

/** The bonus savings of a period on the Bonus tab. */
export const bonusLinkOf = (scope: string, p: Period): RouteLocationRaw => ({
  path: "/products/bonus",
  query: { scope, ...periodQuery(p) },
});

/** All current offers on the Bonus tab. */
export const offersLinkOf = (scope: string): RouteLocationRaw => ({
  path: "/products/bonus",
  query: { scope },
  hash: "#offers",
});

/** The habits on the insights page, for the same scope and period. */
export const habitsLinkOf = (scope: string, p: Period): RouteLocationRaw => ({
  path: "/insights",
  query: { scope, ...periodQuery(p) },
  hash: "#habits",
});
