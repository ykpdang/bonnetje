import { getISOWeek, getISOWeekYear } from "date-fns";
import { i18n } from "../i18n";
import { parseDay, TIME_ZONE, type Period } from "./periods";

/**
 * Number and date formatting.
 *
 * Dates and plain numbers follow the active UI language. Euro amounts are
 * always Dutch, for example "€ 412,30", because the currency is always euro.
 */

/**
 * The Intl locale per UI language. English uses British dates and a decimal
 * point; Dutch uses dates such as "za 14 nov" and a decimal comma.
 */
const INTL_LOCALES: Record<string, string> = { en: "en-GB", nl: "nl-NL" };

function intlLocale(): string {
  const ui = i18n.global.locale.value;
  return INTL_LOCALES[ui] ?? ui;
}

const dateFormats = new Map<string, Intl.DateTimeFormat>();
const numberFormats = new Map<string, Intl.NumberFormat>();

/** A cached date format for the active locale, always in Amsterdam time. */
function dateFormat(name: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const locale = intlLocale();
  const key = `${locale}|${name}`;
  let f = dateFormats.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat(locale, { ...options, timeZone: TIME_ZONE });
    dateFormats.set(key, f);
  }
  return f;
}

function numberFormat(locale: string, name: string, options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = `${locale}|${name}`;
  let f = numberFormats.get(key);
  if (!f) {
    f = new Intl.NumberFormat(locale, options);
    numberFormats.set(key, f);
  }
  return f;
}

// ---- money and changes ----

export type ChangeDirection = "up" | "down" | "flat" | "none";

/** Format integer cents as Dutch euros, for example "€ 412,30", in every UI language. */
export function formatEuro(cents: number): string {
  const euro = numberFormat("nl-NL", "euro", { style: "currency", currency: "EUR" });
  return euro.format(cents / 100).replace(/\s/g, " ");
}

/** Format a budget: whole euros when it has no cents ("€ 350"), else with cents ("€ 12,50"). */
export function formatBudget(cents: number): string {
  return cents % 100 === 0 ? formatWholeEuro(cents) : formatEuro(cents);
}

/** Format integer cents as whole Dutch euros, rounded, for example "€ 354". */
export function formatWholeEuro(cents: number): string {
  const euro = numberFormat("nl-NL", "wholeEuro", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
  });
  return euro.format(Math.round(cents / 100)).replace(/\s/g, " ");
}

/**
 * Format a change ratio (0.05 is +5%) as a whole-number percentage with an arrow.
 *
 * A null or non-finite ratio means there is no history to compare with.
 */
export function formatChange(ratio: number | null): { text: string; dir: ChangeDirection } {
  if (ratio === null || !Number.isFinite(ratio)) {
    return { text: "—", dir: "none" };
  }
  const pct = Math.round(Math.abs(ratio) * 100);
  if (pct === 0) {
    return { text: "0%", dir: "flat" };
  }
  return ratio > 0 ? { text: `▲ ${pct}%`, dir: "up" } : { text: `▼ ${pct}%`, dir: "down" };
}

// ---- numbers ----

/** A plain number with up to 3 decimals, for example "0.512" in English. */
export function formatNumber(n: number): string {
  return numberFormat(intlLocale(), "number", { maximumFractionDigits: 3 }).format(n);
}

/** A ratio as a percentage with one decimal, for example "6.2%" in English and "6,2%" in Dutch. */
export function formatPercent(ratio: number): string {
  return numberFormat(intlLocale(), "percent", {
    style: "percent",
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }).format(ratio);
}

/** The weight of a weighed item, for example "0.512 kg", or else the number of items. */
export function formatQuantity(item: {
  quantity: number;
  weight_amount: number | null;
  weight_unit: string | null;
}): string {
  if (item.weight_amount === null) return formatNumber(item.quantity);
  return `${formatNumber(item.weight_amount)} ${(item.weight_unit ?? "").toLowerCase()}`.trim();
}

/** The weight or pack a sales unit size stands for, for example "500 g" for "los per 500 g". */
export function salesUnitLabel(size: string | null): string {
  return (size ?? "").trim().replace(/^(?:(?:ca\.?|circa)\s*)?(?:(?:los\s+)?per\s+)?/i, "");
}

// ---- dates ----

/** A calendar day, for example "17 Nov 2026". */
export function formatDay(iso: string): string {
  return dateFormat("day", { day: "numeric", month: "short", year: "numeric" }).format(new Date(iso));
}

/** The calendar day of a timestamp without its year, for example "14 Nov". */
export function formatInstantDayMonth(iso: string): string {
  return dateFormat("instantDayMonth", { day: "numeric", month: "short" }).format(new Date(iso));
}

/** A `YYYY-MM-DD` day without its year, for example "26 Jul". */
export function formatDayMonth(day: string): string {
  return dateFormat("dayMonth", { day: "numeric", month: "short" }).format(parseDay(day));
}

/** A `YYYY-MM-DD` day with its weekday and year, for example "Tue 3 Nov 2026". */
export function formatFullDay(day: string): string {
  return dateFormat("fullDay", { weekday: "short", day: "numeric", month: "short", year: "numeric" })
    .format(parseDay(day))
    .replace(",", "");
}

/** The month of a `YYYY-MM-DD` day, for example "July". */
export function formatMonth(day: string): string {
  return dateFormat("monthName", { month: "long" }).format(parseDay(day));
}

/** The short month of a `YYYY-MM-DD` day, for example "Nov". */
export function formatShortMonth(day: string): string {
  return dateFormat("shortMonth", { month: "short" }).format(parseDay(day));
}

/** The short weekday of a `YYYY-MM-DD` day, for example "Mon". */
export function formatWeekday(day: string): string {
  return dateFormat("weekday", { weekday: "short" }).format(parseDay(day));
}

/** A weekday by number, 0 for Monday up to 6 for Sunday, for example "Sunday" or "zondag". */
export function formatWeekdayName(weekday: number): string {
  // 6 January 2025 is a Monday.
  return dateFormat("weekdayName", { weekday: "long" }).format(parseDay(`2025-01-${String(6 + weekday).padStart(2, "0")}`));
}

/** The time of day of a timestamp, for example "14:32". */
export function formatTime(iso: string): string {
  return dateFormat("time", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(iso));
}

/** A date with a time, for example "17 Nov 2026, 10:00". */
export function formatDateTime(iso: string): string {
  return dateFormat("dateTime", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
}

/**
 * A purchase time with its weekday, for example "Sat 14 Nov, 16:32". The year
 * is added when it is not the year of `today` (a `YYYY-MM-DD` day).
 */
export function formatDayTime(iso: string, today: string): string {
  const date = new Date(iso);
  const sameYear = dateFormat("year", { year: "numeric" }).format(date) === today.slice(0, 4);
  const options: Intl.DateTimeFormatOptions = {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  };
  const f = sameYear ? dateFormat("dayTime", options) : dateFormat("dayTimeYear", { ...options, year: "numeric" });
  return f.format(date);
}

/**
 * How long ago a time was, for example "just now", "5 min ago", "2h ago" or
 * "3d ago". A time in the future counts as just now.
 */
export function formatAgo(iso: string, now: number): string {
  const minutes = Math.floor((now - new Date(iso).getTime()) / 60_000);
  const t = i18n.global.t;
  if (minutes < 1) return t("shell.ago.now");
  if (minutes < 60) return t("shell.ago.minutes", { n: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("shell.ago.hours", { n: hours });
  return t("shell.ago.days", { n: Math.floor(hours / 24) });
}

/** Days from start to end, for example "3–9 Nov 2026" or "28 Dec 2026 – 3 Jan 2027". */
export function formatRange(start: string, end: string): string {
  const f = dateFormat("range", { day: "numeric", month: "short", year: "numeric" });
  // Newer ICU versions put spaces around the dash between two day numbers; keep
  // "3–9 Nov" the same on every browser. A dash after a year or a month name keeps them.
  return f.formatRange(parseDay(start), parseDay(end)).replace(/(^|\D)(\d{1,2})\s*–\s*(\d{1,2})(?=\D)/u, "$1$2–$3");
}

/** A label for a period, for example "November 2026", "Week 47, 2026", "2026" or "3–9 Nov 2026". */
export function formatPeriod(p: Period): string {
  const start = parseDay(p.start);
  switch (p.kind) {
    case "range":
      return formatRange(p.start, p.end);
    case "week":
      return i18n.global.t("period.week", { n: getISOWeek(start), year: getISOWeekYear(start) });
    case "month":
      return dateFormat("month", { month: "long", year: "numeric" }).format(start);
    case "year":
      return String(start.getFullYear());
  }
}
