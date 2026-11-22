import { describe, expect, it } from "vitest";
import { formatDayTime, formatPeriod, formatRange } from "../../src/lib/format";
import {
  addToDay,
  daysIn,
  historyRange,
  isDay,
  monthWeeks,
  parseRange,
  rangeBars,
  sameLastYear,
  shiftPeriod,
  yearMonths,
} from "../../src/lib/periods";

const plain = (s: string) => s.replace(/\s/g, " ");
const range = (start: string, end: string) => ({ kind: "range" as const, start, end });

describe("parseRange", () => {
  it("reads inclusive days", () => {
    expect(parseRange("2026-11-03", "2026-11-09")).toEqual(range("2026-11-03", "2026-11-09"));
    expect(parseRange("2026-11-03", "2026-11-03")).toEqual(range("2026-11-03", "2026-11-03"));
  });

  it("refuses missing, malformed, unreal or reversed days", () => {
    expect(parseRange(null, "2026-11-09")).toBeNull();
    expect(parseRange("2026-11-3", "2026-11-09")).toBeNull();
    expect(parseRange("2026-02-30", "2026-03-09")).toBeNull();
    expect(parseRange("2026-11-10", "2026-11-09")).toBeNull();
  });

  it("knows real days", () => {
    expect(isDay("2028-02-29")).toBe(true);
    expect(isDay("2026-02-29")).toBe(false);
  });
});

describe("range comparisons", () => {
  it("counts days across the change to winter time", () => {
    expect(daysIn(range("2026-10-20", "2026-10-30"))).toBe(11);
  });

  it("puts the same number of days directly before", () => {
    expect(shiftPeriod(range("2026-11-03", "2026-11-09"), -1)).toEqual(range("2026-10-27", "2026-11-02"));
    expect(shiftPeriod(range("2026-11-03", "2026-11-09"), 1)).toEqual(range("2026-11-10", "2026-11-16"));
  });

  it("uses the same dates last year", () => {
    expect(sameLastYear(range("2026-11-03", "2026-11-09"))).toEqual(range("2025-11-03", "2025-11-09"));
    expect(sameLastYear(range("2028-02-01", "2028-02-29"))).toEqual(range("2027-02-01", "2027-02-28"));
  });

  it("loads the range before and last year's dates", () => {
    expect(historyRange(range("2026-11-03", "2026-11-09"))).toEqual({ from: "2025-11-03", to: "2026-11-09" });
  });
});

describe("rangeBars", () => {
  it("has a bar per day up to a month", () => {
    const bars = rangeBars(range("2026-11-03", "2026-11-05"));
    expect(bars.map((b) => [b.unit, b.period.start, b.period.end])).toEqual([
      ["day", "2026-11-03", "2026-11-03"],
      ["day", "2026-11-04", "2026-11-04"],
      ["day", "2026-11-05", "2026-11-05"],
    ]);
  });

  it("has weeks cut to the range", () => {
    const bars = rangeBars(range("2026-10-01", "2026-11-25"));
    expect(bars[0]).toEqual({ unit: "week", period: range("2026-10-01", "2026-10-04") });
    expect(bars[1]).toEqual({ unit: "week", period: { kind: "week", start: "2026-10-05", end: "2026-10-11" } });
    expect(bars.at(-1)).toEqual({ unit: "week", period: range("2026-11-23", "2026-11-25") });
  });

  it("has months for a year and years beyond three", () => {
    expect(rangeBars(range("2026-01-01", "2026-12-31")).map((b) => b.period.kind)).toEqual(Array(12).fill("month"));
    expect(rangeBars(range("2020-06-01", "2026-11-21")).map((b) => b.unit)).toEqual(Array(7).fill("year"));
  });
});

describe("picker grids", () => {
  it("covers a month with whole weeks", () => {
    const weeks = monthWeeks("2026-11-21");
    expect(weeks[0].week.start).toBe("2026-10-26");
    expect(weeks.at(-1)!.days.at(-1)).toBe("2026-12-06");
    expect(weeks).toHaveLength(6);
  });

  it("lists the months of a year", () => {
    const months = yearMonths("2026-11-21");
    expect(months).toHaveLength(12);
    expect(months[1]).toEqual({ kind: "month", start: "2026-02-01", end: "2026-02-28" });
  });

  it("moves days by months and years", () => {
    expect(addToDay("2026-01-31", 1, "month")).toBe("2026-02-28");
    expect(addToDay("2028-02-29", -1, "year")).toBe("2027-02-28");
  });
});

describe("range labels", () => {
  it("names the days", () => {
    expect(plain(formatRange("2026-11-03", "2026-11-09"))).toBe("3–9 Nov 2026");
    expect(plain(formatPeriod(range("2026-12-28", "2027-01-03")))).toBe("28 Dec 2026 – 3 Jan 2027");
  });

  it("shows a purchase time with its weekday, and the year only when it is another", () => {
    expect(plain(formatDayTime("2026-11-14T15:32:00Z", "2026-11-21"))).toBe("Sat 14 Nov, 16:32");
    expect(plain(formatDayTime("2025-11-14T15:32:00Z", "2026-11-21"))).toContain("2025");
  });
});
