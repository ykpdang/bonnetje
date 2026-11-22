// @vitest-environment node
import { describe, expect, it } from "vitest";
import type { SavingsTotals, StapleOffer } from "../../src/api/types";
import { offerPrice, savedShare, shownKinds } from "../../src/lib/savings";

const totals = (saved: Partial<Record<string, number>>, spent: number): SavingsTotals => {
  const kinds = (["bonus", "bonus_box", "premium", "receipt", "other"] as const).map((kind) => ({
    kind,
    saved_cents: saved[kind] ?? 0,
    count: saved[kind] ? 1 : 0,
  }));
  return {
    period_from: "2026-11-01",
    period_to: "2026-11-30",
    saved_cents: kinds.reduce((s, k) => s + k.saved_cents, 0),
    spent_cents: spent,
    kinds,
  };
};

const offer = (was: number | null, now: number | null) => ({ was_cents: was, now_cents: now }) as StapleOffer;

describe("savings helpers", () => {
  it("keeps the kinds that saved anything, biggest first", () => {
    expect(shownKinds(totals({ bonus: 100, premium: 300 }, 1000)).map((k) => k.kind)).toEqual(["premium", "bonus"]);
  });

  it("gives the share of what would have been paid without discounts", () => {
    expect(savedShare(totals({ bonus: 250 }, 750))).toBe(25);
    expect(savedShare(totals({}, 750))).toBeNull();
  });

  it("gives the offer price only when the offer lowers it", () => {
    expect(offerPrice(offer(200, 150))).toBe(150);
    expect(offerPrice(offer(200, 200))).toBeNull();
    expect(offerPrice(offer(null, 150))).toBe(150);
    expect(offerPrice(offer(200, null))).toBeNull();
  });
});
