import type { BudgetPace } from "../api/types";
import type { Translate } from "./aggregate";
import { formatBudget, formatDayMonth, formatEuro, formatMonth, formatPercent, formatWholeEuro } from "./format";

/** Texts for the budget pace, personal inflation and deposits. */

/** A change below this (0.05%) reads as "about the same". */
const FLAT_CHANGE = 0.0005;

/**
 * The sentence about where a month's spending is heading, and a note on how it
 * was worked out when that matters.
 */
export function paceText(p: BudgetPace, t: Translate): { headline: string; note: string | null } {
  const note = p.method === "linear" ? t("budget.linear") : null;
  if (p.as_of === null) return { headline: t("budget.notStarted"), note: null };
  if (p.method === "complete") {
    const values = { spent: formatEuro(p.spent_cents), month: formatMonth(p.month_start) };
    return {
      headline:
        p.budget_cents === null
          ? t("budget.completeNoBudget", values)
          : t("budget.complete", { ...values, budget: formatBudget(p.budget_cents) }),
      note: null,
    };
  }
  if (p.projected_cents === null) return { headline: t("budget.tooEarly"), note };
  const values = { amount: formatWholeEuro(p.projected_cents), date: formatDayMonth(p.month_end) };
  return {
    headline:
      p.budget_cents === null
        ? t("budget.paceNoBudget", values)
        : t("budget.paceBudget", { ...values, budget: formatBudget(p.budget_cents) }),
    note,
  };
}

const EUROS = /^\d+(?:\.\d{1,2})?$/;

/**
 * Read an amount in euros as typed, for example "500", "12,50" or "1.234,56".
 *
 * :return: the cents; null for an empty field; undefined for anything that is
 *   not an amount above 0.
 */
export function parseEuros(text: string): number | null | undefined {
  let s = text.replace(/€/g, "").replace(/\s/g, "");
  if (!s) return null;
  if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
  if (!EUROS.test(s)) return undefined;
  const cents = Math.round(Number(s) * 100);
  return cents > 0 ? cents : undefined;
}

/** The sentence about personal inflation, for example "Your groceries cost 6.2% more than a year ago." */
export function inflationText(change: number, t: Translate): string {
  if (Math.abs(change) < FLAT_CHANGE) return t("inflation.flat");
  return t(change > 0 ? "inflation.up" : "inflation.down", { pct: formatPercent(Math.abs(change)) });
}

/** The deposit balance in words, for example "€ 4,35 deposit still out". */
export function depositText(balance: number, t: Translate): string {
  if (balance === 0) return t("deposits.even");
  return t(balance > 0 ? "deposits.out" : "deposits.back", { amount: formatEuro(Math.abs(balance)) });
}
