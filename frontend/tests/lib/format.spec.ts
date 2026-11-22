import { afterEach, describe, expect, it } from "vitest";
import { i18n } from "../../src/i18n";
import {
  formatAgo,
  formatChange,
  formatDateTime,
  formatDay,
  formatDayMonth,
  formatDayTime,
  formatEuro,
  formatFullDay,
  formatMonth,
  formatNumber,
  formatPercent,
  formatPeriod,
  formatRange,
  formatShortMonth,
  formatWeekday,
  formatWholeEuro,
  formatBudget,
  salesUnitLabel,
  formatQuantity,
} from "../../src/lib/format";
import { periodFor } from "../../src/lib/periods";

const plain = (s: string) => s.replace(/ | /g, " ");

/** Switch the UI language; formatting follows any locale, also one without messages. */
const setLocale = (locale: string) => {
  (i18n.global.locale as unknown as { value: string }).value = locale;
};

afterEach(() => {
  setLocale("en");
});

describe("formatEuro", () => {
  it("formats cents as Dutch euros", () => {
    expect(plain(formatEuro(41230))).toBe("€ 412,30");
  });

  it("formats negative amounts", () => {
    expect(plain(formatEuro(-250))).toBe("€ -2,50");
  });

  it("stays Dutch in another UI language", () => {
    setLocale("de");
    expect(plain(formatEuro(41230))).toBe("€ 412,30");
  });

  it("rounds to whole euros", () => {
    expect(plain(formatWholeEuro(35403))).toBe("€ 354");
    expect(plain(formatWholeEuro(5754))).toBe("€ 58");
    expect(plain(formatWholeEuro(123456))).toBe("€ 1.235");
  });

  it("keeps the cents of a budget that has some", () => {
    expect(plain(formatBudget(35000))).toBe("€ 350");
    expect(plain(formatBudget(1250))).toBe("€ 12,50");
  });
});

describe("formatChange", () => {
  it("shows a decrease with a down arrow", () => {
    expect(formatChange(-0.08)).toEqual({ text: "▼ 8%", dir: "down" });
  });

  it("shows an increase with an up arrow", () => {
    expect(formatChange(0.031)).toEqual({ text: "▲ 3%", dir: "up" });
  });

  it("shows a dash when there is no history", () => {
    expect(formatChange(null)).toEqual({ text: "—", dir: "none" });
  });

  it("treats a ratio that rounds to zero as flat", () => {
    expect(formatChange(0.004)).toEqual({ text: "0%", dir: "flat" });
    expect(formatChange(-0.004)).toEqual({ text: "0%", dir: "flat" });
    expect(formatChange(0)).toEqual({ text: "0%", dir: "flat" });
  });

  it("shows a dash for non-finite ratios", () => {
    expect(formatChange(Infinity)).toEqual({ text: "—", dir: "none" });
    expect(formatChange(NaN)).toEqual({ text: "—", dir: "none" });
  });
});

describe("numbers", () => {
  it("uses a decimal point in English", () => {
    expect(formatNumber(0.512)).toBe("0.512");
    expect(formatNumber(2)).toBe("2");
  });

  it("follows the UI language", () => {
    setLocale("nl");
    expect(formatNumber(0.512)).toBe("0,512");
  });

  it("shows weight with its unit, or else the item count", () => {
    expect(formatQuantity({ quantity: 1, weight_amount: 0.512, weight_unit: "KG" })).toBe("0.512 kg");
    expect(formatQuantity({ quantity: 2, weight_amount: null, weight_unit: null })).toBe("2");
  });
});

describe("dates", () => {
  it("formats days in Amsterdam time, British style", () => {
    expect(formatDay("2026-11-16T23:30:00Z")).toBe("17 Nov 2026");
    expect(formatDayMonth("2026-07-26")).toBe("26 Jul");
    expect(formatMonth("2026-07-01")).toBe("July");
    expect(formatDateTime("2026-11-17T10:00:00Z")).toBe("17 Nov 2026, 11:00");
  });

  it("follows the UI language", () => {
    setLocale("nl");
    expect(formatDay("2026-11-17T10:00:00Z")).toBe("17 nov 2026");
  });
});

describe("Dutch", () => {
  it("formats euros, numbers and percentages the Dutch way", () => {
    setLocale("nl");
    expect(plain(formatEuro(2780))).toBe("€ 27,80");
    expect(formatNumber(1234.5)).toBe("1.234,5");
    expect(formatPercent(0.062)).toBe("6,2%");
  });

  it("uses Dutch weekdays and months", () => {
    setLocale("nl");
    expect(formatDayTime("2026-11-14T15:32:00Z", "2026-11-22")).toBe("za 14 nov, 16:32");
    expect(formatFullDay("2026-11-03")).toBe("di 3 nov 2026");
    expect(formatWeekday("2026-11-16")).toBe("ma");
    expect(formatShortMonth("2026-03-01")).toBe("mrt");
    expect(formatMonth("2026-07-01")).toBe("juli");
    expect(formatRange("2026-11-03", "2026-11-09")).toBe("3–9 nov 2026");
    expect(formatPeriod(periodFor("month", "2026-11-10"))).toBe("november 2026");
  });

  it("uses Dutch messages for periods and times ago", () => {
    setLocale("nl");
    const now = Date.parse("2026-11-22T12:00:00Z");
    expect(formatPeriod(periodFor("week", "2026-11-21"))).toBe("Week 47, 2026");
    expect(formatAgo("2026-11-22T11:55:00Z", now)).toBe("5 min geleden");
    expect(formatAgo("2026-11-22T11:59:30Z", now)).toBe("zojuist");
  });
});

describe("formatPercent", () => {
  it("shows one decimal with a decimal point in English", () => {
    expect(formatPercent(0.062)).toBe("6.2%");
  });
});

describe("formatPeriod", () => {
  it("labels months, weeks and years", () => {
    expect(formatPeriod(periodFor("month", "2026-11-10"))).toBe("November 2026");
    expect(formatPeriod(periodFor("week", "2026-11-21"))).toBe("Week 47, 2026");
    expect(formatPeriod(periodFor("year", "2026-11-10"))).toBe("2026");
  });

  it("uses the ISO week year", () => {
    expect(formatPeriod(periodFor("week", "2027-01-01"))).toBe("Week 53, 2026");
  });
});

describe("salesUnitLabel", () => {
  it("drops the words around the weight a loose product is priced for", () => {
    expect(salesUnitLabel("los per 500 g")).toBe("500 g");
    expect(salesUnitLabel("per kg")).toBe("kg");
    expect(salesUnitLabel("ca. 500 g")).toBe("500 g");
    expect(salesUnitLabel("500 g")).toBe("500 g");
    expect(salesUnitLabel(null)).toBe("");
  });
});
