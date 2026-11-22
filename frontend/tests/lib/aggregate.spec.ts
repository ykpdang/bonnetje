import { describe, expect, it } from "vitest";
import type { Line } from "../../src/api/types";
import { i18n } from "../../src/i18n";
import {
  bucketChange,
  bucketLabel,
  comparisons,
  drillBuckets,
  inPeriod,
  listShares,
  periodTotal,
  stackedSeries,
  topBuckets,
  unbarredCents,
} from "../../src/lib/aggregate";
import { periodFor } from "../../src/lib/periods";
import { lines, receipts } from "../../src/mocks/fixtures";

const t = i18n.global.t;
const nov = periodFor("month", "2026-11-15");
const oct = periodFor("month", "2026-10-15");
const novLines = inPeriod(lines, nov);
const novReceipts = inPeriod(receipts, nov);

describe("listShares", () => {
  const total = (shares: (number | undefined)[]) => shares.reduce<number>((s, x) => s + (x ?? 0), 0);

  it("adds up to 1 over the fixture buckets, deposit and stamps included", () => {
    const shares = listShares(topBuckets(novLines, novReceipts).map((b) => b.cents));
    expect(shares.every((s) => s !== undefined)).toBe(true);
    expect(total(shares)).toBeCloseTo(1);
  });

  it("gives a negative bucket no bar and keeps it out of the denominator", () => {
    const cents = [800, 150, 50, -40];
    const shares = listShares(cents);
    expect(shares).toEqual([0.8, 0.15, 0.05, undefined]);
    expect(total(shares)).toBeCloseTo(1);
    expect(unbarredCents(cents)).toBe(-40);
  });

  it("gives nothing a bar when no amount is positive", () => {
    expect(listShares([0, -5])).toEqual([undefined, undefined]);
  });
});

describe("inPeriod", () => {
  it("keeps items inside the Amsterdam period", () => {
    expect(novReceipts.map((r) => r.id)).toEqual([3, 4, 5]);
    expect(novLines).toHaveLength(14);
  });

  it("uses the Amsterdam day, not the UTC day", () => {
    const late = [{ purchased_at: "2026-10-31T23:30:00Z" }];
    expect(inPeriod(late, nov)).toHaveLength(1);
    expect(inPeriod(late, oct)).toHaveLength(0);
  });
});

describe("topBuckets", () => {
  const buckets = topBuckets(novLines, novReceipts);

  it("adds up to the receipt totals exactly", () => {
    const sum = buckets.reduce((s, b) => s + b.cents, 0);
    expect(sum).toBe(periodTotal(receipts, nov));
    expect(sum).toBe(3892);
  });

  it("has a deposit bucket and an adjustment of 5", () => {
    expect(buckets.find((b) => b.kind === "deposit")?.cents).toBe(50);
    expect(buckets.find((b) => b.kind === "adjustment")?.cents).toBe(5);
  });

  it("has a stamps bucket of 50 placed after the deposit", () => {
    expect(buckets.find((b) => b.kind === "stamps")?.cents).toBe(50);
    expect(buckets.find((b) => b.kind === "stamps")?.key).toBe("stamps");
  });

  it("sorts by cents with unknown, deposit, stamps and adjustment last", () => {
    expect(buckets.map((b) => b.key)).toEqual([
      "group:dairy",
      "ah:6401",
      "group:drinks",
      "ah:1301",
      "unknown",
      "deposit",
      "stamps",
      "adjustment",
    ]);
    expect(buckets.map((b) => b.cents)).toEqual([1614, 798, 647, 378, 350, 50, 50, 5]);
  });

  it("omits deposit and adjustment when zero", () => {
    const r = receipts.filter((x) => x.id === 6);
    const l = lines.filter((x) => x.receipt_id === 6);
    const out = topBuckets(l, r);
    expect(out.map((b) => b.kind)).toEqual(["ah", "ah", "group"]);
    expect(out.reduce((s, b) => s + b.cents, 0)).toBe(567);
  });

  it("labels a rest bucket with the translated suffix", () => {
    const rest = buckets.find((b) => b.key === "ah:6401")!;
    expect(rest.rest).toBe(true);
    expect(bucketLabel(rest, t)).toBe("Groente, aardappelen (rest)");
  });

  it("translates the special bucket labels", () => {
    const label = (kind: string) => bucketLabel(buckets.find((b) => b.kind === kind)!, t);
    expect(label("unknown")).toBe("Unknown");
    expect(label("deposit")).toBe("Statiegeld");
    expect(label("stamps")).toBe("Savings stamps");
    expect(label("adjustment")).toBe("Adjustments");
  });

  it("keeps the lines on each bucket", () => {
    const dairy = buckets[0];
    expect(dairy.lines).toHaveLength(5);
  });
});

describe("drillBuckets", () => {
  const dairy = novLines.filter((l) => l.group.key === "group:dairy");

  it("gives the member categories at depth 0", () => {
    const b = drillBuckets(dairy, 0);
    expect(b.map((x) => [x.label, x.cents, x.kind])).toEqual([
      ["Kaas", 1098, "category"],
      ["Melk", 516, "category"],
    ]);
  });

  it("gives categories one level deeper", () => {
    expect(drillBuckets(dairy, 1).map((x) => x.label)).toEqual(["Jonge kaas", "Halfvolle melk"]);
  });

  it("gives product buckets past the end of the path", () => {
    const b = drillBuckets(dairy, 2);
    expect(b.every((x) => x.kind === "product")).toBe(true);
    expect(b.map((x) => [x.webshopId, x.cents])).toEqual([
      [1002, 1098],
      [1001, 516],
    ]);
  });

  it("groups unresolved products by name", () => {
    const unknown = novLines.filter((l) => l.group.kind === "unknown");
    const b = drillBuckets(unknown, 0);
    expect(b).toHaveLength(1);
    expect(b[0]).toMatchObject({ kind: "product", label: "DIV ARTIKEL", cents: 350, webshopId: undefined });
  });
});

describe("periodTotal", () => {
  it("sums receipt totals in the period", () => {
    expect(periodTotal(receipts, oct)).toBe(2497);
    expect(periodTotal(receipts, nov)).toBe(3892);
  });
});

describe("comparisons", () => {
  it("is null without enough history", () => {
    const c = comparisons(receipts, nov, "2026-10-01T08:00:00Z");
    expect(c.previous).toBeCloseTo((3892 - 2497) / 2497);
    expect(c.lastYear).toBeNull();
    expect(c.avg6).toBeNull();
    expect(c.avg12).toBeNull();
  });

  it("compares with last year and averages when history is long enough", () => {
    const c = comparisons(receipts, nov, "2025-01-01T08:00:00Z");
    expect(c.lastYear).toBeCloseTo((3892 - 567) / 567);
    expect(c.avg6).toBeCloseTo((3892 - 2497 / 6) / (2497 / 6));
  });

  it("is null when there is no first purchase", () => {
    expect(comparisons(receipts, nov, null)).toEqual({
      previous: null,
      lastYear: null,
      avg6: null,
      avg12: null,
    });
  });

  it("is null when the base is 0", () => {
    const dec = periodFor("month", "2026-12-15");
    const c = comparisons(receipts.filter((r) => r.id !== 3 && r.id !== 4 && r.id !== 5), dec, "2025-01-01T08:00:00Z");
    expect(c.previous).toBeNull();
  });
});

describe("bucketChange", () => {
  const octLines = inPeriod(lines, oct);

  it("compares the net of one bucket", () => {
    expect(bucketChange(novLines, octLines, "group:dairy")).toBeCloseTo((1614 - 886) / 886);
  });

  it("is null when the bucket was empty before", () => {
    expect(bucketChange(novLines, [], "group:dairy")).toBeNull();
  });
});

describe("stackedSeries", () => {
  const base = lines[0];
  const keys = [1, 2, 3, 4, 5, 6, 7];
  const synthetic: Line[] = keys.map((k) => ({
    ...base,
    id: 100 + k,
    purchased_at: k % 2 ? "2026-11-05T10:00:00Z" : "2026-10-05T10:00:00Z",
    net_cents: k * 100,
    deposit_cents: 0,
    group: { key: `group:g${k}`, kind: "group", name: `G${k}`, color: null, rest: false },
  }));
  // One receipt per line, paying exactly the line.
  const syntheticReceipts = synthetic.map((l) => ({
    ...receipts[0],
    id: l.id,
    purchased_at: l.purchased_at,
    total_cents: l.net_cents,
    stamps_cents: 0,
  }));

  it("keeps the top N and folds the rest into other", () => {
    const out = stackedSeries(synthetic, syntheticReceipts, [oct, nov], 5);
    expect(out.series).toHaveLength(6);
    expect(out.series.map((s) => s.key)).toEqual([
      "group:g7",
      "group:g6",
      "group:g5",
      "group:g4",
      "group:g3",
      "other",
    ]);
    const other = out.series[5];
    expect(other.values).toEqual([200, 100]);
    expect(out.labels).toHaveLength(2);
  });

  it("puts values in the matching period", () => {
    const out = stackedSeries(synthetic, syntheticReceipts, [oct, nov], 5);
    expect(out.series[0].values).toEqual([0, 700]);
    expect(out.series[1].values).toEqual([600, 0]);
  });

  it("adds up to the receipt totals in every period, with deposit, stamps and adjustment", () => {
    const periods = [oct, nov];
    const out = stackedSeries(lines, receipts, periods, 2);
    const keys = out.series.map((s) => s.key);
    expect(keys.slice(-3)).toEqual(["deposit", "stamps", "adjustment"]);
    periods.forEach((p, i) => {
      const bar = out.series.reduce((s, x) => s + x.values[i], 0);
      expect(bar).toBe(periodTotal(receipts, p));
    });
  });

  it("leaves out special series that are zero in every period", () => {
    const out = stackedSeries(synthetic, syntheticReceipts, [oct, nov], 5);
    const keys = out.series.map((s) => s.key);
    for (const special of ["deposit", "stamps", "adjustment"]) expect(keys).not.toContain(special);
  });
});
