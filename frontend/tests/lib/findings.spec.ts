import { describe, expect, it } from "vitest";
import { i18n } from "../../src/i18n";
import { findingKey, findingText } from "../../src/lib/findings";
import { periodFor } from "../../src/lib/periods";
import { anomalies, GROUP_DAIRY, AH_VEGETABLES } from "../../src/mocks/fixtures";
import type { Finding } from "../../src/api/types";

const t = i18n.global.t;
const NOVEMBER = periodFor("month", "2026-11-21");
const WEEK = periodFor("week", "2026-11-18");
const YEAR = periodFor("year", "2026-11-21");

describe("findingText", () => {
  it("describes each kind of finding", () => {
    expect(anomalies.map((f) => findingText(f, t, NOVEMBER))).toEqual([
      "You spent € 844,80 in November, € 354 more than a usual month (€ 491). Mostly Zuivel (+€ 57).",
      "Zuivel: € 40,00 this month, usually about € 22,00. Mostly AH Jonge kaas (€ 11,98).",
      "AH Jonge kaas: € 9,98/kg → € 11,98/kg (+20%), highest in a year. About € 24 a year more at your usual amount.",
      "Switched from Arla Halfvolle melk (€ 1,59/l) to AH Halfvolle melk (€ 1,35/l): about € 1,08 a month less.",
      "Not bought lately: AH Volkoren brood (usually every 20 days, last bought 26 Jul).",
      "New regular: Lays chips (4 times in 8 weeks, € 12,80 so far).",
    ]);
  });

  describe("spend_up", () => {
    const base: Finding = { kind: "spend_up", total_cents: 71426, usual_cents: 51095, drivers: [], last_year_cents: null };

    it("names the period it is about", () => {
      expect(findingText({ ...base, total_cents: 30000, usual_cents: 12500 }, t, WEEK)).toBe(
        "You spent € 300,00 in week 47, € 175 more than a usual week (€ 125). Spread over many categories.",
      );
      expect(findingText(base, t, YEAR)).toBe(
        "You spent € 714,26 in 2026, € 203 more than a usual year (€ 511). Spread over many categories.",
      );
    });

    it("names two drivers and the same month last year", () => {
      const f: Finding = {
        ...base,
        drivers: [
          { group: AH_VEGETABLES, extra_cents: 5754 },
          { group: GROUP_DAIRY, extra_cents: 3106 },
        ],
        last_year_cents: 70912,
      };
      expect(findingText(f, t, periodFor("month", "2026-03-01"))).toBe(
        "You spent € 714,26 in March, € 203 more than a usual month (€ 511). " +
          "Mostly Groente, aardappelen (rest) (+€ 58) and Zuivel (+€ 31). About the same as March 2025 (€ 709).",
      );
    });
  });

  it("leaves out the top product when there is none", () => {
    const f: Finding = {
      kind: "category_spike",
      group: { key: "unknown", kind: "unknown", name: "", color: null, rest: false },
      current_cents: 500,
      usual_cents: 100,
      top_product: null,
    };
    const text = findingText(f, t, NOVEMBER);
    expect(text).toContain("Unknown");
    expect(text).toContain("€ 5,00");
    expect(text).toContain("€ 1,00");
  });

  it("names the tag of the receipt behind a spike", () => {
    const f: Finding = {
      kind: "category_spike",
      group: { key: "unknown", kind: "unknown", name: "", color: null, rest: false },
      current_cents: 500,
      usual_cents: 100,
      top_product: { webshop_id: 1, title: "Chips", cents: 300 },
      tag: "party",
    };
    expect(findingText(f, t, NOVEMBER)).toBe(
      "Unknown: € 5,00 this month, usually about € 1,00. Mostly Chips (€ 3,00). Most of it is on a receipt tagged “party”.",
    );
  });

  describe("price_rise", () => {
    const rise: Finding = {
      kind: "price_rise",
      webshop_id: 1,
      title: "Augurken",
      unit: "item",
      before_cents: 235,
      now_cents: 275,
      months_high: 7,
      yearly_extra_cents: 820,
      before_size: null,
      now_size: null,
      now_pack_cents: null,
    };

    it("shows prices per item without a unit and a shorter high", () => {
      expect(findingText(rise, t, NOVEMBER)).toBe(
        "Augurken: € 2,35 → € 2,75 (+17%), highest in 7 months. About € 8 a year more at your usual amount.",
      );
      expect(findingText({ ...rise, months_high: 1 }, t, NOVEMBER)).toContain("highest in a month.");
    });

    it("shows prices per litre", () => {
      expect(findingText({ ...rise, unit: "l" }, t, NOVEMBER)).toContain("€ 2,35/l → € 2,75/l");
    });

    it("names the new and old pack size when the pack changed", () => {
      const f: Finding = {
        ...rise,
        title: "Chips naturel",
        unit: "kg",
        before_cents: 1107,
        now_cents: 1245,
        yearly_extra_cents: 310,
        before_size: "225 g",
        now_size: "200 g",
        now_pack_cents: 249,
      };
      expect(findingText(f, t, NOVEMBER)).toBe(
        "Chips naturel: now 200 g for € 2,49 (was 225 g), +12% per kg. About € 3 a year more.",
      );
    });
  });

  it("says a month more for a dearer switch", () => {
    const f: Finding = {
      kind: "switched",
      from_webshop_id: 1,
      from_title: "AH Komkommer",
      to_webshop_id: 2,
      to_title: "AH Biologisch Komkommer",
      unit: "item",
      from_cents: 95,
      to_cents: 165,
      monthly_change_cents: 140,
    };
    expect(findingText(f, t, NOVEMBER)).toBe(
      "Switched from AH Komkommer (€ 0,95) to AH Biologisch Komkommer (€ 1,65): about € 1,40 a month more.",
    );
  });
});

describe("findingKey", () => {
  it("names what a finding is about, but never a period's spend", () => {
    expect(anomalies.map(findingKey)).toEqual([
      null,
      "category_spike:group:dairy",
      "price_rise:1002",
      "switched:9001:1001",
      "staple_lapsed:3001",
      "new_regular:4001",
    ]);
  });
});
