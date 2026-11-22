import { describe, expect, it } from "vitest";
import { i18n } from "../../src/i18n";
import { DEFAULT_HABITS } from "../../src/mocks/insights";
import { followUpText, habitHeadline, hasHabits, inTen, itemName, smallTripsText, stapleText } from "../../src/lib/habits";
import type { Habits } from "../../src/api/types";

const t = i18n.global.t as unknown as (key: string, named?: Record<string, unknown>, plural?: number) => string;

describe("habit texts", () => {
  it("rounds shares to n in 10", () => {
    expect([inTen(0.38), inTen(0.62), inTen(0.04)]).toEqual([4, 6, 0]);
  });

  it("says mostly when a staple is not always bought one at a time, and every day for a daily one", () => {
    const staple = { ...DEFAULT_HABITS.staples[0], single_share: 0.85, days_apart: 1 };
    expect(stapleText(staple, t)).toBe(
      "You bought halfvolle melk on 58 trips in the last 12 months, almost always one at a time, every day.",
    );
  });

  it("does not say a big shop saves trips when it does not", () => {
    const followUps = { ...DEFAULT_HABITS.follow_ups!, share: 0.7, other_share: 0.5, average_cents: null };
    expect(followUpText(followUps, DEFAULT_HABITS, t)).toEqual([
      "After a big shop (€ 52 or more) you are back within 36 hours about 7 times in 10 (16 of 42).",
      "After other trips that is 5 in 10.",
    ]);
  });

  it("shows the big-shop amount it was given, and nothing without one", () => {
    const lower = { ...DEFAULT_HABITS, big_shop_cents: 2500 };
    expect(followUpText(DEFAULT_HABITS.follow_ups!, lower, t)[0]).toContain("(€ 25 or more)");
    expect(followUpText(DEFAULT_HABITS.follow_ups!, { ...DEFAULT_HABITS, big_shop_cents: null }, t)).toEqual([]);
    expect(smallTripsText(DEFAULT_HABITS.small_trips!, { small_trip_cents: null }, t)).toEqual([]);
  });

  it("keeps a product's own capital letters and lowers a subcategory's", () => {
    expect(itemName({ key: "category:1", name: "Halfvolle melk" })).toBe("halfvolle melk");
    expect(itemName({ key: "product:1", name: "AH Halfvolle melk" })).toBe("AH Halfvolle melk");
  });

  it("picks a staple for the overview line, else the follow-up items, else nothing", () => {
    expect(habitHeadline(DEFAULT_HABITS, t)).toBe(
      "Take two halfvolle melk on your big shop: you bought it on 58 separate trips, mostly one at a time.",
    );
    const noStaples: Habits = { ...DEFAULT_HABITS, staples: [] };
    expect(habitHeadline(noStaples, t)).toBe(
      "After a big shop you are often back within 36 hours for halfvolle melk. Add them to your big-shop list.",
    );
    const nothing: Habits = { ...noStaples, follow_ups: null, rhythm: null, small_trips: null };
    expect(habitHeadline(nothing, t)).toBeNull();
    expect(hasHabits(nothing)).toBe(false);
  });
});
