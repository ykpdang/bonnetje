import { describe, expect, it } from "vitest";
import { i18n } from "../../src/i18n";
import type { BudgetPace } from "../../src/api/types";
import { depositText, inflationText, paceText, parseEuros } from "../../src/lib/insights";

const t = i18n.global.t;

const PACE: BudgetPace = {
  month_start: "2026-11-01",
  month_end: "2026-11-30",
  as_of: "2026-11-21",
  spent_cents: 37800,
  projected_cents: 54012,
  method: "curve",
  share: 0.7,
  budget_cents: 50000,
  categories: [],
};

describe("paceText", () => {
  it("projects to the month's end against the budget", () => {
    expect(paceText(PACE, t)).toEqual({
      headline: "At this pace about € 540 by 30 Nov (budget € 500).",
      note: null,
    });
  });

  it("leaves out the budget when there is none", () => {
    const headline = paceText({ ...PACE, budget_cents: null }, t).headline;
    expect(headline).toMatch(/€ 540\b.*30 Nov/);
    expect(headline).not.toContain("budget");
  });

  it("says when the pace is even because history is short", () => {
    expect(paceText({ ...PACE, method: "linear" }, t).note).toBe(
      "Based on an even pace: there is not enough history yet for your usual pattern.",
    );
  });

  it("says when it is too early or the month has not started", () => {
    expect(paceText({ ...PACE, projected_cents: null }, t).headline).toBe(
      "Too early in the month to tell where it is heading.",
    );
    expect(paceText({ ...PACE, as_of: null, method: null, projected_cents: null }, t).headline).toBe(
      "This month has not started yet.",
    );
  });

  it("sums up a finished month", () => {
    const done = { ...PACE, as_of: "2026-11-30", method: "complete" as const, projected_cents: 51210, spent_cents: 51210 };
    expect(paceText(done, t).headline).toMatch(/€ 512,10.*November.*budget € 500/);
    const withoutBudget = paceText({ ...done, budget_cents: null }, t).headline;
    expect(withoutBudget).toMatch(/€ 512,10.*November/);
    expect(withoutBudget).not.toContain("budget");
  });
});

describe("parseEuros", () => {
  it.each([
    ["500", 50000],
    ["500,5", 50050],
    ["1.234,56", 123456],
    ["€ 12.50", 1250],
    ["  7 ", 700],
  ])("reads %s", (text, cents) => {
    expect(parseEuros(text)).toBe(cents);
  });

  it("gives null for an empty field and undefined for nonsense", () => {
    expect(parseEuros("  ")).toBeNull();
    expect(parseEuros("abc")).toBeUndefined();
    expect(parseEuros("0")).toBeUndefined();
    expect(parseEuros("-5")).toBeUndefined();
    expect(parseEuros("1,234")).toBeUndefined();
  });
});

describe("inflationText", () => {
  it("says how much more or less the groceries cost", () => {
    expect(inflationText(0.0624, t)).toMatch(/6\.2%.*\bmore\b/);
    expect(inflationText(-0.031, t)).toMatch(/3\.1%.*\bless\b/);
    const same = inflationText(0.0004, t);
    expect(same).toContain("same");
    expect(same).not.toMatch(/%/);
  });
});

describe("depositText", () => {
  it("names the deposit still out, or returned beyond what was paid", () => {
    expect(depositText(435, t)).toContain("€ 4,35");
    expect(depositText(-120, t)).toContain("€ 1,20");
    expect(depositText(-120, t)).toContain("more returned");
    expect(depositText(0, t)).toBe("All deposit returned");
  });
});
