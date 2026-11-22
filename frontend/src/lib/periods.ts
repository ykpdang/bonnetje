import { TZDate } from "@date-fns/tz";
import {
  addDays,
  addMonths,
  addWeeks,
  addYears,
  differenceInCalendarDays,
  endOfISOWeek,
  endOfMonth,
  endOfYear,
  format,
  getISOWeek,
  getISOWeekYear,
  getISOWeeksInYear,
  startOfISOWeek,
  startOfISOWeekYear,
  startOfDay,
  startOfMonth,
  startOfYear,
  subYears,
} from "date-fns";

export const TIME_ZONE = "Europe/Amsterdam";

export type PeriodKind = "week" | "month" | "year";

/** A calendar period, or "range": any days from start to end. */
export type ViewKind = PeriodKind | "range";

/** A period with inclusive `YYYY-MM-DD` bounds. */
export interface Period {
  kind: ViewKind;
  start: string;
  end: string;
}

const DAY = "yyyy-MM-dd";
const DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
const HISTORY_PERIODS = 12;
/** The longest range in days whose chart has a bar per day, per week and per month. */
const DAY_BARS_UP_TO = 31;
const WEEK_BARS_UP_TO = 26 * 7;
const MONTH_BARS_UP_TO = 3 * 366;

/** The start of a `YYYY-MM-DD` day in Amsterdam. */
export function parseDay(day: string): TZDate {
  const [y, m, d] = day.split("-").map(Number);
  return new TZDate(y, m - 1, d, TIME_ZONE);
}

function toDay(date: Date): string {
  return format(date, DAY);
}

function build(kind: PeriodKind, start: Date, end: Date): Period {
  return { kind, start: toDay(start), end: toDay(end) };
}

/** The period of the given kind that contains `day`. */
export function periodFor(kind: PeriodKind, day: string): Period {
  const d = parseDay(day);
  switch (kind) {
    case "week":
      return build(kind, startOfISOWeek(d), endOfISOWeek(d));
    case "month":
      return build(kind, startOfMonth(d), endOfMonth(d));
    case "year":
      return build(kind, startOfYear(d), endOfYear(d));
  }
}

/** Whether a string is a real `YYYY-MM-DD` day. */
export function isDay(value: string | null | undefined): value is string {
  if (!value || !DAY_PATTERN.test(value)) return false;
  return toDay(parseDay(value)) === value;
}

/** A range from `from` to `to`, both included, or null when either is no real day or from is after to. */
export function parseRange(from: string | null | undefined, to: string | null | undefined): Period | null {
  if (!isDay(from) || !isDay(to) || from > to) return null;
  return { kind: "range", start: from, end: to };
}

/** The number of days in a period, both ends included. */
export function daysIn(p: Period): number {
  return differenceInCalendarDays(parseDay(p.end), parseDay(p.start)) + 1;
}

/** Every `YYYY-MM-DD` day of a period, first to last. */
export function daysOf(p: Period): string[] {
  const start = parseDay(p.start);
  return Array.from({ length: daysIn(p) }, (_, i) => toDay(addDays(start, i)));
}

/**
 * Move a period by `n` periods of the same kind (negative goes back). A range
 * moves by its own length, so -1 gives the same number of days just before it.
 */
export function shiftPeriod(p: Period, n: number): Period {
  const start = parseDay(p.start);
  if (p.kind === "range") {
    const days = daysIn(p) * n;
    return { kind: "range", start: toDay(addDays(start, days)), end: toDay(addDays(parseDay(p.end), days)) };
  }
  const shifted =
    p.kind === "week" ? addWeeks(start, n) : p.kind === "month" ? addMonths(start, n) : addYears(start, n);
  return periodFor(p.kind, toDay(shifted));
}

/** The `n` periods before `p`, newest first. */
export function previousPeriods(p: Period, n: number): Period[] {
  return Array.from({ length: n }, (_, i) => shiftPeriod(p, -(i + 1)));
}

/**
 * The matching period one year earlier.
 *
 * Weeks keep their ISO week number; week 53 falls back to the last week of a
 * year that has only 52. A range keeps its dates; 29 February becomes the 28th.
 */
export function sameLastYear(p: Period): Period {
  const start = parseDay(p.start);
  if (p.kind === "range") {
    return { kind: "range", start: toDay(subYears(start, 1)), end: toDay(subYears(parseDay(p.end), 1)) };
  }
  if (p.kind !== "week") {
    return periodFor(p.kind, toDay(subYears(start, 1)));
  }
  const year = getISOWeekYear(start) - 1;
  const week = Math.min(getISOWeek(start), getISOWeeksInYear(new TZDate(year, 0, 4, TIME_ZONE)));
  const first = startOfISOWeekYear(new TZDate(year, 0, 4, TIME_ZONE));
  return periodFor("week", toDay(addDays(first, (week - 1) * 7)));
}

/** The month a week belongs to: the month of its Thursday, which holds most of its days. */
export function monthOfWeek(week: Period): Period {
  return periodFor("month", toDay(addDays(parseDay(week.start), 3)));
}

/** The Amsterdam calendar day of an ISO timestamp. */
export function amsterdamDay(iso: string): string {
  return toDay(new TZDate(iso, TIME_ZONE));
}

/** Today's date in Amsterdam. */
export function todayAmsterdam(): string {
  return toDay(TZDate.tz(TIME_ZONE));
}

/** Milliseconds until the next day starts in Amsterdam. */
export function msUntilNextDay(): number {
  const now = TZDate.tz(TIME_ZONE);
  return startOfDay(addDays(now, 1)).getTime() - now.getTime();
}

/**
 * The date range the overview loads: the 12 previous periods and the same period
 * last year. For a range: the range before it and the same dates last year.
 */
export function historyRange(p: Period): { from: string; to: string } {
  const before = p.kind === "range" ? [shiftPeriod(p, -1)] : previousPeriods(p, HISTORY_PERIODS);
  const starts = [...before, sameLastYear(p)].map((x) => x.start);
  const from = starts.reduce((a, b) => (a < b ? a : b));
  return { from, to: p.end };
}

/** The unit of one bar in a chart: a day, or a week, month or year. */
export type BarUnit = "day" | PeriodKind;

export interface Bar {
  unit: BarUnit;
  /** The part of the unit inside the range; kind "range" when the unit is cut off or a day. */
  period: Period;
}

/**
 * Split a range into chart bars: days up to a month, weeks up to half a year,
 * months up to three years, and years beyond that. The first and last bar are
 * cut to the range.
 */
export function rangeBars(p: Period): Bar[] {
  const days = daysIn(p);
  if (days <= DAY_BARS_UP_TO) {
    return Array.from({ length: days }, (_, i) => {
      const day = toDay(addDays(parseDay(p.start), i));
      return { unit: "day" as const, period: { kind: "range" as const, start: day, end: day } };
    });
  }
  const unit: PeriodKind = days <= WEEK_BARS_UP_TO ? "week" : days <= MONTH_BARS_UP_TO ? "month" : "year";
  const bars: Bar[] = [];
  let whole = periodFor(unit, p.start);
  while (whole.start <= p.end) {
    const start = whole.start < p.start ? p.start : whole.start;
    const end = whole.end > p.end ? p.end : whole.end;
    const cut = start !== whole.start || end !== whole.end;
    bars.push({ unit, period: cut ? { kind: "range", start, end } : whole });
    whole = shiftPeriod(whole, 1);
  }
  return bars;
}

/** The weeks shown in a month calendar: Monday to Sunday, covering every day of the month of `day`. */
export function monthWeeks(day: string): { week: Period; days: string[] }[] {
  const month = periodFor("month", day);
  const weeks: { week: Period; days: string[] }[] = [];
  let week = periodFor("week", month.start);
  while (week.start <= month.end) {
    const first = parseDay(week.start);
    weeks.push({ week, days: Array.from({ length: 7 }, (_, i) => toDay(addDays(first, i))) });
    week = shiftPeriod(week, 1);
  }
  return weeks;
}

/** The twelve months of the year of `day`. */
export function yearMonths(day: string): Period[] {
  const year = parseDay(day).getFullYear();
  return Array.from({ length: 12 }, (_, i) => periodFor("month", `${year}-${String(i + 1).padStart(2, "0")}-01`));
}

/** Move a `YYYY-MM-DD` day by whole months or years, keeping it a real day. */
export function addToDay(day: string, n: number, unit: "month" | "year"): string {
  const d = parseDay(day);
  return toDay(unit === "month" ? addMonths(d, n) : addYears(d, n));
}

