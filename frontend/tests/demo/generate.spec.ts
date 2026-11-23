import { describe, expect, it } from "vitest";
import type { Finding, Habits, Line, Me, Receipt, StapleOffers } from "../../src/api/types";
import { generateDemo } from "../../src/demo/generate";
import type { DemoPattern, DemoProduct } from "../../src/demo/pattern";
import { amsterdamDay } from "../../src/lib/periods";
import type { MockDb } from "../../src/mocks/db";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { server } from "../../src/mocks/node";
import fixture from "./pattern.fixture.json";

const pattern = fixture as unknown as DemoPattern;
const TODAY = "2026-11-21";
const db = generateDemo(pattern, TODAY);
const demoUser = db.viewer!;
const others = db.users.map((u) => u.id).filter((id) => id !== demoUser);
const productOf = new Map(pattern.products.map((p) => [p.webshop_id, p]));

const dayMs = (day: string) => Date.parse(`${day}T00:00:00Z`);
/** Days from the Amsterdam day of a timestamp to `today`. */
const daysAgo = (iso: string, today = TODAY) => (dayMs(today) - dayMs(amsterdamDay(iso))) / 86_400_000;
const addDays = (day: string, n: number) => new Date(dayMs(day) + n * 86_400_000).toISOString().slice(0, 10);
/** 0 is Monday. */
const weekdayOf = (iso: string) => (new Date(dayMs(amsterdamDay(iso))).getUTCDay() + 6) % 7;

const receiptsOf = (data: MockDb, userId: string): Receipt[] => data.receipts.filter((r) => r.user_id === userId);
const linesOf = (data: MockDb, userId: string, webshopId: number): Line[] =>
  data.lines.filter((l) => l.user_id === userId && l.webshop_id === webshopId);

/** The weekday a user shops on most. */
function favouriteDay(data: MockDb, userId: string): number {
  const counts = [0, 0, 0, 0, 0, 0, 0];
  for (const r of receiptsOf(data, userId)) counts[weekdayOf(r.purchased_at)]++;
  return counts.indexOf(Math.max(...counts));
}

/** The price a product's change points give on a day. */
function priceAt(p: DemoProduct, ago: number): number {
  const point = [...p.prices].reverse().find(([pointAgo]) => pointAgo >= ago) ?? p.prices[0];
  return point[1];
}

function findingOf<K extends Finding["kind"]>(data: MockDb, kind: K): Extract<Finding, { kind: K }> | undefined {
  return data.anomalies.find((f): f is Extract<Finding, { kind: K }> => f.kind === kind);
}

/** The fixture with extra products, so a member's trips are not capped by the products on offer. */
function withMoreProducts(): DemoPattern {
  const wide = structuredClone(pattern);
  for (let i = 0; i < 60; i++) {
    wide.products.push({
      ...structuredClone(pattern.products[8]),
      key: 100 + i,
      webshop_id: 2000 + i,
      hq_id: 6000 + i,
      title: `AH Product ${i}`,
      trip_share: 0.1,
    });
  }
  return wide;
}

describe("generateDemo", () => {
  it("makes a household of three, owned by the logged-in demo user, each with receipts", () => {
    expect(db.users).toHaveLength(3);
    expect(new Set(db.users.map((u) => u.display_name)).size).toBe(3);
    expect(db.households).toHaveLength(1);
    const members = db.households[0].members;
    expect(new Set(members.map((m) => m.user_id))).toEqual(new Set(db.users.map((u) => u.id)));
    expect(members.find((m) => m.role === "owner")?.user_id).toBe(demoUser);
    for (const user of db.users) {
      expect(receiptsOf(db, user.id).length).toBeGreaterThan(0);
      expect(db.ahAccounts[user.id]).toMatchObject({ status: "ok", last_sync_at: db.now });
    }
  });

  it("ends the history on today and starts it about history_days before", () => {
    const days = db.receipts.map((r) => amsterdamDay(r.purchased_at)).sort();
    expect(days[days.length - 1] <= TODAY).toBe(true);
    expect(days[0] >= addDays(TODAY, -pattern.history_days)).toBe(true);
    expect(days[0] <= addDays(TODAY, -pattern.history_days + 7)).toBe(true);
  });

  it("has receipts of the demo user in the current month on its 2nd day", () => {
    const today = "2026-03-02";
    const early = generateDemo(pattern, today);
    const days = receiptsOf(early, early.viewer!).map((r) => amsterdamDay(r.purchased_at));
    expect(days.filter((d) => d.startsWith("2026-03")).length).toBeGreaterThan(0);
    expect(days.every((d) => d <= today)).toBe(true);
  });

  it("puts the pattern's last trip on today when it was days before the file was written", () => {
    const later = structuredClone(pattern);
    later.history_days += 3;
    for (const p of later.products) {
      p.first_days_ago += 3;
      p.last_days_ago += 3;
      p.prices = p.prices.map(([ago, cents]) => [ago + 3, cents]);
    }
    expect(generateDemo(later, TODAY)).toEqual(db);
  });

  it("gives the same data for the same pattern, day and seed", () => {
    expect(generateDemo(pattern, TODAY, 7)).toEqual(generateDemo(pattern, TODAY, 7));
    expect(generateDemo(pattern, TODAY, 7)).not.toEqual(generateDemo(pattern, TODAY, 8));
  });

  it("buys a product only between its first and last day", () => {
    const outside = db.lines.filter((l) => {
      if (l.webshop_id === null) return false;
      const p = productOf.get(l.webshop_id)!;
      const ago = daysAgo(l.purchased_at);
      return ago > p.first_days_ago || ago < p.last_days_ago;
    });
    expect(outside).toEqual([]);
  });

  it("prices lines by the product's price change points", () => {
    const known = db.lines.filter((l) => l.webshop_id !== null);
    const wrong = known.filter((l) => l.shelf_price_cents !== priceAt(productOf.get(l.webshop_id!)!, daysAgo(l.purchased_at)));
    expect(known.length).toBeGreaterThan(0);
    expect(wrong).toEqual([]);
  });

  it("takes titles, pictures and facts from the pattern", () => {
    expect(db.products.find((p) => p.webshop_id === 1001)).toMatchObject({
      title: "AH Halfvolle melk",
      image_url: "https://example.com/melk.png",
      category_path: [{ id: 1, name: "Zuivel, eieren" }, { id: 11, name: "Melk" }],
    });
    expect(db.productExtras?.[1001]?.facts?.nutri_score).toBe("A");
    expect(db.productExtras?.[1002]).toBeUndefined();
  });

  it("plans the demo user's trips by the weekday weights", () => {
    const weekdays = receiptsOf(db, demoUser).map((r) => weekdayOf(r.purchased_at));
    expect(weekdays.filter((w) => w === 1 || w === 6)).toEqual([]);
    expect(favouriteDay(db, demoUser)).toBe(5);
  });

  it("gives the other members other products and other favourite days", () => {
    const bought = (userId: string) => new Set(db.lines.filter((l) => l.user_id === userId).map((l) => l.webshop_id));
    for (const other of others) {
      expect(bought(other)).not.toEqual(bought(demoUser));
      expect(favouriteDay(db, other)).not.toBe(favouriteDay(db, demoUser));
    }
  });

  it("gives one other member smaller trips and the other larger ones", () => {
    const wide = generateDemo(withMoreProducts(), TODAY);
    const meanSize = (userId: string) => {
      const own = receiptsOf(wide, userId);
      return own.reduce((s, r) => s + r.line_count, 0) / own.length;
    };
    const wideOthers = wide.users.map((u) => u.id).filter((id) => id !== wide.viewer);
    const [smaller, larger] = wideOthers.map(meanSize).sort((a, b) => a - b);
    expect(smaller).toBeLessThan(meanSize(wide.viewer!));
    expect(larger).toBeGreaterThan(meanSize(wide.viewer!));
  });

  it("adds every receipt up from its lines' net amounts and deposits", () => {
    for (const r of db.receipts) {
      const lines = db.lines.filter((l) => l.receipt_id === r.id);
      expect(lines.length).toBe(r.line_count);
      expect(r.total_cents).toBe(lines.reduce((s, l) => s + l.net_cents + l.deposit_cents, 0));
      expect(r.discount_total_cents).toBe(lines.reduce((s, l) => s + l.discount_share_cents, 0));
    }
  });
});

/** The hour of a timestamp in Amsterdam. */
const amsterdamHour = (iso: string) =>
  Number(new Date(iso).toLocaleString("en-GB", { timeZone: "Europe/Amsterdam", hour: "2-digit", hourCycle: "h23" }));

describe("generateDemo early in the month", () => {
  // The fixture's demo user never shops on Tuesday or Sunday.
  it.each(["2026-12-01", "2026-11-01", "2026-03-01"])("has a receipt of the demo user on %s, a day without weight", (today) => {
    const data = generateDemo(pattern, today);
    const days = receiptsOf(data, data.viewer!).map((r) => amsterdamDay(r.purchased_at));
    expect(days.filter((d) => d.startsWith(today.slice(0, 7)))).not.toEqual([]);
    expect(data.receipts.filter((r) => r.purchased_at >= data.now)).toEqual([]);
  });
});

describe("generateDemo at the visitor's time", () => {
  it("makes now the time given, with trips on today only before it, at 09:00", () => {
    for (let i = 0; i < 7; i++) {
      const today = addDays(TODAY, i);
      // 09:00 in Amsterdam.
      const now = `${today}T08:00:00Z`;
      const data = generateDemo(pattern, today, 1, now);
      expect(data.now).toBe(now);
      expect(data.receipts.filter((r) => r.purchased_at >= now).map((r) => r.purchased_at)).toEqual([]);
    }
    const saturday = generateDemo(pattern, TODAY, 1, `${TODAY}T08:00:00Z`);
    expect(saturday.receipts.filter((r) => amsterdamDay(r.purchased_at) === TODAY)).not.toEqual([]);
  });

  it("puts no trip on today just after midnight, nor on the evening before", () => {
    // 00:05 in Amsterdam.
    const now = "2026-11-20T23:05:00Z";
    const data = generateDemo(pattern, TODAY, 1, now);
    expect(data.receipts.filter((r) => r.purchased_at >= now).map((r) => r.purchased_at)).toEqual([]);
    expect(data.receipts.filter((r) => amsterdamDay(r.purchased_at) === TODAY)).toEqual([]);
    // The fixture has trips from 09:00 to 20:00 only.
    const hours = new Set(data.receipts.map((r) => amsterdamHour(r.purchased_at)));
    expect([...hours].filter((h) => h < 9 || h > 19)).toEqual([]);
  });

  it("keeps the demo user's month just after midnight on its 2nd day, by a trip on the 1st", () => {
    // 2026-12-02 00:05 in Amsterdam; the 1st is a Tuesday, without weight.
    const data = generateDemo(pattern, "2026-12-02", 1, "2026-12-01T23:05:00Z");
    const days = receiptsOf(data, data.viewer!).map((r) => amsterdamDay(r.purchased_at));
    expect(days.filter((d) => d.startsWith("2026-12"))).toEqual(["2026-12-01"]);
  });

  it("has nothing in the month just after midnight on its 1st day, but the history up to it", () => {
    // 2026-12-01 00:05 in Amsterdam.
    const data = generateDemo(pattern, "2026-12-01", 1, "2026-11-30T23:05:00Z");
    expect(data.receipts.filter((r) => amsterdamDay(r.purchased_at) >= "2026-12-01")).toEqual([]);
    expect(receiptsOf(data, data.viewer!).length).toBeGreaterThan(0);
  });
});

describe("generateDemo habits, offers and times", () => {
  it("has no receipt after now", () => {
    for (let i = 0; i < 7; i++) {
      const data = generateDemo(pattern, addDays(TODAY, i));
      expect(data.receipts.filter((r) => r.purchased_at >= data.now).map((r) => r.purchased_at)).toEqual([]);
    }
  });

  it("builds the habits from the demo user's trips and products", async () => {
    server.use(...handlers(makeDb(db)));
    const res = await fetch(`/api/habits?scope=me&date=${TODAY}`);
    expect(res.status).toBe(200);
    const habits = (await res.json()) as Habits;
    // A trip is the receipts of one buyer less than an hour apart, in the year up to today.
    const from = addDays(TODAY, -364);
    const times = receiptsOf(db, demoUser)
      .filter((r) => amsterdamDay(r.purchased_at) >= from)
      .map((r) => Date.parse(r.purchased_at))
      .sort((a, b) => a - b);
    expect(habits.trips).toBe(times.filter((t, i) => i === 0 || t - times[i - 1] >= 3_600_000).length);
    expect(habits.staples.length).toBeGreaterThan(0);
    const known = new Set(db.products.map((p) => p.webshop_id));
    const named = [...habits.staples, ...(habits.follow_ups?.items ?? [])].map((item) => item.webshop_id);
    expect(named.filter((id) => id === null || !known.has(id))).toEqual([]);
    expect(habits.rhythm?.now.trips_per_week).toBeGreaterThan(0);
  });

  it("puts offers on the demo user's regular products that are often on Bonus", async () => {
    server.use(...handlers(makeDb(db)));
    const res = await fetch("/api/offers?scope=me");
    expect(res.status).toBe(200);
    const offers = (await res.json()) as StapleOffers;
    const known = new Set(db.products.map((p) => p.webshop_id));
    expect(offers.items.map((o) => o.webshop_id)).toContain(1009);
    expect(offers.items.filter((o) => !known.has(o.webshop_id))).toEqual([]);
  });
});

describe("generateDemo findings", () => {
  it("reports the cheese's price rise from the demo user's purchases", () => {
    const rise = findingOf(db, "price_rise");
    expect(rise).toMatchObject({ webshop_id: 1002, title: "AH Jong belegen kaas", unit: "kg", before_cents: 998, now_cents: 1298 });
    const latest = linesOf(db, demoUser, 1002).sort((a, b) => a.purchased_at.localeCompare(b.purchased_at)).pop()!;
    expect(latest.shelf_price_cents).toBe(rise!.now_cents);
    expect(rise!.yearly_extra_cents).toBeGreaterThan(0);
  });

  it("reports the bread the demo user stopped buying, on its last day", () => {
    const lapsed = findingOf(db, "staple_lapsed");
    const lastDay = linesOf(db, demoUser, 1003).map((l) => amsterdamDay(l.purchased_at)).sort().pop();
    expect(lapsed).toMatchObject({ webshop_id: 1003, title: "AH Volkoren brood", last_bought: lastDay });
    expect(lapsed!.usual_days).toBeGreaterThan(0);
  });

  it("reports the tomatoes the demo user started buying", () => {
    const fresh = findingOf(db, "new_regular");
    const lines = linesOf(db, demoUser, 1006);
    expect(fresh).toMatchObject({
      webshop_id: 1006,
      title: "AH Snoeptomaten 250 g",
      weeks_window: 8,
      times: new Set(lines.map((l) => amsterdamDay(l.purchased_at))).size,
      spent_cents: lines.reduce((s, l) => s + l.net_cents, 0),
    });
  });

  it("reports a switch when another bread takes the stopped bread's place", () => {
    const switched = structuredClone(pattern);
    switched.products.push({
      ...structuredClone(pattern.products[2]),
      key: 11,
      webshop_id: 1011,
      hq_id: 5011,
      title: "AH Speltbrood",
      prices: [[95, 279]],
      first_days_ago: 95,
      last_days_ago: 0,
    });
    const data = generateDemo(switched, TODAY);
    expect(findingOf(data, "switched")).toMatchObject({
      from_webshop_id: 1003,
      to_webshop_id: 1011,
      unit: "item",
      from_cents: 229,
      to_cents: 279,
    });
    expect(findingOf(data, "staple_lapsed")).toBeUndefined();
  });

  it("is served by the mock handlers", async () => {
    server.use(...handlers(makeDb(db)));
    const me = await fetch("/api/me");
    expect(me.status).toBe(200);
    expect(((await me.json()) as Me).display_name).toBe(db.users.find((u) => u.id === demoUser)!.display_name);
    const receipts = await fetch("/api/receipts?scope=me");
    expect(receipts.status).toBe(200);
    expect(await receipts.json()).toHaveLength(receiptsOf(db, demoUser).length);
    const anomalies = await fetch(`/api/anomalies?scope=me&period=month&date=${TODAY}`);
    expect(anomalies.status).toBe(200);
    expect(await anomalies.json()).toEqual(db.anomalies);
  });
});
