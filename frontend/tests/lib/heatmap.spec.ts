import { describe, expect, it } from "vitest";
import type { Receipt } from "../../src/api/types";
import { dailyTotals, HEAT_WEEKS, heatLevels, heatWeeks, lastYearStart } from "../../src/lib/heatmap";

const receipt = (id: number, at: string, total: number): Receipt => ({
  id,
  user_id: "u",
  purchased_at: at,
  store: null,
  total_cents: total,
  discount_total_cents: 0,
  stamps_cents: 0,
  line_count: 1,
  excluded: false,
  tags: [],
});

describe("heatLevels", () => {
  it("ranks spending days into four levels by quarter", () => {
    const levelOf = heatLevels([100, 200, 300, 400, 500, 600, 700, 800]);
    expect([100, 200, 300, 400, 500, 600, 700, 800].map(levelOf)).toEqual([1, 1, 2, 2, 3, 3, 4, 4]);
  });

  it("keeps one huge day from making every other day pale", () => {
    const levelOf = heatLevels([1000, 1200, 1500, 50000]);
    expect([1000, 1200, 1500, 50000].map(levelOf)).toEqual([1, 2, 3, 4]);
  });

  it("gives equal totals the same level and days without spending level 0", () => {
    const levelOf = heatLevels([0, 500, 500, 500, -200]);
    expect(levelOf(500)).toBe(4);
    expect(levelOf(0)).toBe(0);
    expect(levelOf(-200)).toBe(0);
    expect(heatLevels([])(100)).toBe(0);
  });
});

describe("dailyTotals", () => {
  it("adds up receipts per Amsterdam day", () => {
    const totals = dailyTotals([
      receipt(1, "2026-11-02T09:00:00Z", 1000),
      receipt(2, "2026-11-02T18:00:00Z", 250),
      // 23:30 UTC is already the next day in Amsterdam.
      receipt(3, "2026-11-02T23:30:00Z", 400),
    ]);
    expect(totals.get("2026-11-02")).toEqual({ cents: 1250, receipts: 2 });
    expect(totals.get("2026-11-03")).toEqual({ cents: 400, receipts: 1 });
  });
});

describe("heatWeeks", () => {
  it("lays the days out in week columns from Monday, empty outside the range", () => {
    // 4 November 2026 is a Wednesday, 10 November a Tuesday.
    const weeks = heatWeeks("2026-11-04", "2026-11-10", new Map([["2026-11-05", { cents: 300, receipts: 1 }]]));
    expect(weeks).toHaveLength(2);
    expect(weeks[0].slice(0, 2)).toEqual([null, null]);
    expect(weeks[0][2]?.day).toBe("2026-11-04");
    expect(weeks[0][3]).toEqual({ day: "2026-11-05", cents: 300, receipts: 1, level: 4 });
    expect(weeks[1][1]?.day).toBe("2026-11-10");
    expect(weeks[1].slice(2)).toEqual([null, null, null, null, null]);
  });

  it("ranks only the days inside the range", () => {
    const totals = new Map([
      ["2026-11-02", { cents: 100, receipts: 1 }],
      ["2026-11-03", { cents: 900, receipts: 1 }],
      ["2026-12-01", { cents: 99999, receipts: 1 }],
    ]);
    const days = heatWeeks("2026-11-02", "2026-11-08", totals).flat();
    expect(days.map((d) => d?.level)).toEqual([2, 4, 0, 0, 0, 0, 0]);
  });

  it("covers 53 weeks for the last twelve months", () => {
    const start = lastYearStart("2026-11-22");
    // 22 November 2026 is a Sunday; its week starts on Monday 16 November.
    expect(start).toBe("2025-11-17");
    expect(heatWeeks(start, "2026-11-22", new Map())).toHaveLength(HEAT_WEEKS);
  });
});
