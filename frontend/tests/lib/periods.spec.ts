import { describe, expect, it } from "vitest";
import {
  amsterdamDay,
  historyRange,
  periodFor,
  previousPeriods,
  sameLastYear,
  shiftPeriod,
  todayAmsterdam,
} from "../../src/lib/periods";

describe("periodFor", () => {
  it("returns the Monday to Sunday week", () => {
    expect(periodFor("week", "2026-11-21")).toEqual({
      kind: "week",
      start: "2026-11-16",
      end: "2026-11-22",
    });
  });

  it("starts a week in the previous year when needed", () => {
    expect(periodFor("week", "2027-01-01").start).toBe("2026-12-28");
  });

  it("returns the calendar month", () => {
    expect(periodFor("month", "2026-02-10")).toEqual({
      kind: "month",
      start: "2026-02-01",
      end: "2026-02-28",
    });
  });

  it("returns the calendar year", () => {
    expect(periodFor("year", "2026-06-15")).toEqual({
      kind: "year",
      start: "2026-01-01",
      end: "2026-12-31",
    });
  });
});

describe("shiftPeriod", () => {
  it("moves weeks, months and years", () => {
    expect(shiftPeriod(periodFor("week", "2026-11-21"), -1).start).toBe("2026-11-09");
    expect(shiftPeriod(periodFor("month", "2026-01-15"), -1)).toMatchObject({
      start: "2025-12-01",
      end: "2025-12-31",
    });
    expect(shiftPeriod(periodFor("year", "2026-01-15"), 1).start).toBe("2027-01-01");
  });
});

describe("previousPeriods", () => {
  it("lists previous periods newest first", () => {
    const list = previousPeriods(periodFor("month", "2026-11-10"), 3);
    expect(list.map((p) => p.start)).toEqual(["2026-10-01", "2026-09-01", "2026-08-01"]);
  });
});

describe("sameLastYear", () => {
  it("uses the same ISO week number for weeks", () => {
    expect(sameLastYear(periodFor("week", "2026-11-21"))).toEqual({
      kind: "week",
      start: "2025-11-17",
      end: "2025-11-23",
    });
  });

  it("falls back to the last week when last year has no week 53", () => {
    // 2020 has 53 ISO weeks, 2019 has 52.
    const w53 = periodFor("week", "2020-12-31");
    expect(sameLastYear(w53).start).toBe("2019-12-23");
  });

  it("shifts months and years by a year", () => {
    expect(sameLastYear(periodFor("month", "2026-11-10")).start).toBe("2025-11-01");
    expect(sameLastYear(periodFor("year", "2026-11-10")).start).toBe("2025-01-01");
  });
});

describe("amsterdamDay", () => {
  it("rolls late UTC evenings into the next Amsterdam day", () => {
    expect(amsterdamDay("2026-11-30T23:30:00Z")).toBe("2026-12-01");
  });

  it("handles the spring DST change", () => {
    expect(amsterdamDay("2026-03-29T00:30:00Z")).toBe("2026-03-29");
  });
});

describe("todayAmsterdam", () => {
  it("returns a YYYY-MM-DD date", () => {
    expect(todayAmsterdam()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe("historyRange", () => {
  it("covers 12 previous periods and the same period last year", () => {
    expect(historyRange(periodFor("month", "2026-11-10"))).toEqual({
      from: "2025-11-01",
      to: "2026-11-30",
    });
  });

  it("reaches back to last year for weeks", () => {
    const r = historyRange(periodFor("week", "2026-11-21"));
    expect(r.from).toBe("2025-11-17");
    expect(r.to).toBe("2026-11-22");
  });
});
