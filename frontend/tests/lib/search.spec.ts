import { describe, expect, it } from "vitest";
import type { Receipt } from "../../src/api/types";
import {
  GROUP_LIMIT,
  RECENT_LIMIT,
  fold,
  matchesWords,
  parseAmount,
  parseDateQuery,
  receiptMatches,
  rememberSearch,
  searchNamed,
  searchReceipts,
} from "../../src/lib/search";

const receipt = (id: number, at: string, store: string | null, total: number): Receipt => ({
  id,
  user_id: "u",
  purchased_at: at,
  store,
  total_cents: total,
  discount_total_cents: 0,
  stamps_cents: 0,
  line_count: 3,
  excluded: false,
  tags: [],
});

const R = [
  receipt(1, "2026-11-14T10:00:00Z", "AH Centrum, Amsterdam", 2780),
  receipt(2, "2026-11-03T10:00:00Z", "AH Oost, Amsterdam", 1152),
  receipt(3, "2025-11-14T10:00:00Z", "AH XL Café", 2799),
  receipt(4, "2026-10-02T10:00:00Z", null, 500),
];

describe("fold and matchesWords", () => {
  it("ignores case and accents", () => {
    expect(fold("  Crème BRÛLÉE ")).toBe("creme brulee");
    expect(matchesWords("Crème fraîche", "CREME fraiche")).toBe(true);
  });

  it("needs every word", () => {
    expect(matchesWords("AH Halfvolle melk", "melk halfvolle")).toBe(true);
    expect(matchesWords("AH Halfvolle melk", "melk kaas")).toBe(false);
    expect(matchesWords("anything", "   ")).toBe(false);
  });
});

describe("parseDateQuery", () => {
  it("reads day and month in several forms", () => {
    expect(parseDateQuery("14 nov")).toEqual({ day: 14, month: 11, year: null });
    expect(parseDateQuery("14 November 2026")).toEqual({ day: 14, month: 11, year: 2026 });
    expect(parseDateQuery("14-11")).toEqual({ day: 14, month: 11, year: null });
    expect(parseDateQuery("3/11/2026")).toEqual({ day: 3, month: 11, year: 2026 });
    expect(parseDateQuery("2026-11-14")).toEqual({ day: 14, month: 11, year: 2026 });
    expect(parseDateQuery("14 okt")).toEqual({ day: 14, month: 10, year: null });
  });

  it("reads a month alone", () => {
    expect(parseDateQuery("nov")).toEqual({ day: null, month: 11, year: null });
    expect(parseDateQuery("mei 2025")).toEqual({ day: null, month: 5, year: 2025 });
  });

  it("rejects anything else", () => {
    for (const text of ["melk", "32 nov", "14 xyz", "13-13", "27,80", ""]) {
      expect(parseDateQuery(text)).toBeNull();
    }
  });
});

describe("parseAmount", () => {
  it("reads euros with a comma or a dot", () => {
    expect(parseAmount("27,80")).toEqual({ cents: 2780, exact: true });
    expect(parseAmount("€ 27.8")).toEqual({ cents: 2780, exact: true });
    expect(parseAmount("27")).toEqual({ cents: 2700, exact: false });
  });

  it("rejects text", () => {
    expect(parseAmount("melk")).toBeNull();
    expect(parseAmount("27,801")).toBeNull();
  });
});

describe("receiptMatches and searchReceipts", () => {
  it("matches a day and month in any year", () => {
    expect(searchReceipts(R, "14 nov").map((r) => r.id)).toEqual([1, 3]);
  });

  it("matches a year", () => {
    expect(searchReceipts(R, "14 nov 2025").map((r) => r.id)).toEqual([3]);
  });

  it("matches a month", () => {
    expect(searchReceipts(R, "oct").map((r) => r.id)).toEqual([4]);
  });

  it("matches an exact total, and whole euros as a range", () => {
    expect(searchReceipts(R, "27,80").map((r) => r.id)).toEqual([1]);
    expect(searchReceipts(R, "27").map((r) => r.id)).toEqual([1, 3]);
  });

  it("matches a store by its words", () => {
    expect(searchReceipts(R, "oost amsterdam").map((r) => r.id)).toEqual([2]);
    expect(searchReceipts(R, "cafe").map((r) => r.id)).toEqual([3]);
    expect(receiptMatches(R[3], "ah")).toBe(false);
  });

  it("lists the newest first and stops at the limit", () => {
    const many = Array.from({ length: 12 }, (_, i) =>
      receipt(i, `2026-11-${String(i + 1).padStart(2, "0")}T10:00:00Z`, "AH", 100),
    );
    const found = searchReceipts(many, "AH");
    expect(found).toHaveLength(GROUP_LIMIT);
    expect(found[0].id).toBe(11);
  });
});

describe("searchNamed", () => {
  const entries = [{ name: "Halfvolle melk" }, { name: "Melk" }, { name: "Karnemelk" }, { name: "Kaas" }];

  it("puts names where a word starts first", () => {
    expect(searchNamed(entries, "melk").map((e) => e.name)).toEqual(["Halfvolle melk", "Melk", "Karnemelk"]);
    expect(searchNamed(entries, "half").map((e) => e.name)).toEqual(["Halfvolle melk"]);
  });

  it("limits the result", () => {
    expect(searchNamed(entries, "e", 1)).toHaveLength(1);
  });
});

describe("rememberSearch", () => {
  it("puts the newest first without repeats", () => {
    expect(rememberSearch(["melk", "kaas"], "  Kaas ")).toEqual(["Kaas", "melk"]);
  });

  it("ignores an empty search", () => {
    expect(rememberSearch(["melk"], "  ")).toEqual(["melk"]);
  });

  it("keeps a limited number", () => {
    const many = Array.from({ length: RECENT_LIMIT + 3 }, (_, i) => `q${i}`);
    const next = rememberSearch(many, "new");
    expect(next).toHaveLength(RECENT_LIMIT);
    expect(next[0]).toBe("new");
  });
});
