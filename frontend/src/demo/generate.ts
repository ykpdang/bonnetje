import type { AhAccount, Finding, Line, Platform, Product, Receipt } from "../api/types";
import type { MockDb, MockOffer } from "../mocks/db";
import { LOGIN_URLS } from "../mocks/fixtures";
import {
  addDays,
  daysBetween,
  int,
  median,
  mulberry32,
  pick,
  type Rng,
  shuffle,
  STORES,
  toUtcIso,
  UNKNOWN_ITEMS,
  uuid,
  weekday,
} from "../mocks/generate";
import { priced } from "../mocks/prices";
import { pathOf } from "../mocks/resolve";
import { demoHabits } from "./habits";
import type { DemoPattern, DemoProduct } from "./pattern";

/**
 * The demo's receipts, made up from a pattern file.
 *
 * A household of three shops up to now, over as many days as the pattern's history, with the pattern's last
 * trip on today. The demo user follows the pattern as it is. The other two each buy about half of the products,
 * on their own weekdays and hours, with smaller or larger trips. A trip's size is drawn from the pattern's trip
 * sizes; its products are drawn from those bought around that day, weighted by how often they were bought. Lines
 * are priced by the product's price change points. The habits are the demo user's, and a few of the demo user's
 * regular products are on offer.
 */

/** The demo user first; size scales the pattern's trip sizes. */
const MEMBERS = [
  { name: "Sanne", size: 1, platform: "ios" },
  { name: "Daan", size: 0.6, platform: "android" },
  { name: "Lotte", size: 1.3, platform: "ios" },
] as const;
const HOUSEHOLD_NAME = "Thuis";
/** Share of the products another member buys. */
const OTHER_PRODUCT_SHARE = 0.5;
/** How much another member's own weekday and hour weights count; the rest is spread evenly. */
const OWN_WEIGHT = 0.75;
/** Share of a member's trips to their usual store. */
const USUAL_STORE_SHARE = 0.8;
/** A deposit return is a number of bottles of this deposit. */
const BOTTLE_CENTS = 25;
/** The offers put on the demo user's regular products, most often on Bonus first; one per product. */
const OFFERS: ((title: string, cents: number) => MockOffer)[] = [
  (title, cents) => ({ kind: "bonus", label: "25% korting", offer_title: title, mechanism: "PERCENTAGE", share: 0.25, now_cents: Math.round(cents * 0.75) }),
  (title, cents) => ({ kind: "bonus", label: `2 voor ${((cents * 1.5) / 100).toFixed(2)}`, offer_title: title, mechanism: "X_FOR_Y", share: 0.25, now_cents: null }),
  (title, cents) => ({ kind: "premium", label: "10% korting", offer_title: title, mechanism: "PERCENTAGE", share: 0.1, now_cents: Math.round(cents * 0.9) }),
  () => ({ kind: "personal", label: "1+1 gratis", offer_title: null, mechanism: "X_PLUS_Y_FREE", share: 0.5, now_cents: null }),
];
/** Days a product must be bought on in the last year to get an offer, as the offers count a staple. */
const OFFER_MIN_DAYS = 2;

/** The days a price rise, a lapsed staple and a new regular are looked for in. */
const RISE_DAYS = 60;
const LAPSED_DAYS = 120;
const NEW_REGULAR_DAYS = 56;

interface Member {
  id: string;
  name: string;
  platform: Platform;
  products: DemoProduct[];
  weekday: number[];
  hour: number[];
  size: number;
  store: string;
}

/** One day a product was bought on a trip, as the findings read it. */
interface Bought {
  day: string;
  ago: number;
  price: number;
  /** Items, or kg for a weighed product. */
  units: number;
  net: number;
}

/**
 * Draw an index by weight.
 *
 * :param weights: Weights of which at least one is above 0.
 * :return: The index.
 */
function weighted(rng: Rng, weights: number[]): number {
  let left = rng() * weights.reduce((s, w) => s + w, 0);
  for (let i = 0; i < weights.length; i++) {
    left -= weights[i];
    if (left < 0) return i;
  }
  let last = weights.length - 1;
  while (weights[last] <= 0) last--;
  return last;
}

const sum = (xs: number[]) => xs.reduce((s, x) => s + x, 0);
const favourite = (weights: number[]) => weights.indexOf(Math.max(...weights));

/**
 * Another member's weekday weights: the pattern's shuffled, spread a little over every day.
 *
 * :param taken: The favourite days of earlier members; the member's favourite day is not one of them, and is
 *     added to it.
 * :return: The weights.
 */
function otherWeekdays(rng: Rng, weights: number[], taken: Set<number>): number[] {
  const out = shuffle(rng, weights);
  const top = favourite(out);
  if (taken.has(top)) {
    const to = pick(rng, [0, 1, 2, 3, 4, 5, 6].filter((d) => !taken.has(d)));
    [out[top], out[to]] = [out[to], out[top]];
  }
  taken.add(favourite(out));
  return out.map((w) => OWN_WEIGHT * w + (1 - OWN_WEIGHT) / out.length);
}

/**
 * Another member's hour weights: the pattern's shuffled among the hours the pattern has trips in, spread a little
 * over those hours.
 *
 * :return: The weights.
 */
function otherHours(rng: Rng, weights: number[]): number[] {
  const open = weights.flatMap((w, hour) => (w > 0 ? [hour] : []));
  const moved = shuffle(rng, open.map((hour) => weights[hour]));
  const out = weights.map(() => 0);
  open.forEach((hour, i) => (out[hour] = OWN_WEIGHT * moved[i] + (1 - OWN_WEIGHT) / open.length));
  return out;
}

/**
 * The days a member shops on, oldest first; a day can come more than once.
 *
 * The first day with weight has a trip, so the history starts on time. The month of today has a trip when its
 * days up to the last one have any: on the day with the most weight, or on the last day when none has weight.
 *
 * :param weights: The member's weekday weights.
 * :param last: The last day a trip can be on: today, or the day before when no hour of today has ended yet.
 * :return: One day per trip.
 */
function tripDays(rng: Rng, weights: number[], perWeek: number, start: string, today: string, last: string): string[] {
  const days: string[] = [];
  const open: string[] = [];
  for (let day = start; day <= last; day = addDays(day, 1)) {
    const expected = perWeek * weights[weekday(day)];
    if (expected > 0) open.push(day);
    const count = Math.floor(expected) + (rng() < expected % 1 ? 1 : 0);
    for (let i = 0; i < count; i++) days.push(day);
  }
  if (open.length && days[0] !== open[0]) days.unshift(open[0]);
  const month = today.slice(0, 7);
  if (last.startsWith(month) && !days.some((day) => day.startsWith(month))) {
    const thisMonth = open.filter((day) => day.startsWith(month));
    // The day with the most weight; the latest of equals.
    const best = thisMonth.reduce<string | null>(
      (found, day) => (found === null || weights[weekday(day)] >= weights[weekday(found)] ? day : found),
      null,
    );
    days.push(best ?? last);
  }
  return days;
}

/** The shelf price of a product a number of days ago: that of the last change point on or before the day. */
function priceAt(p: DemoProduct, ago: number): number {
  let price = p.prices[0][1];
  for (const [pointAgo, cents] of p.prices) if (pointAgo >= ago) price = cents;
  return price;
}

/**
 * Draw products without repeats, each by its trip share.
 *
 * :param count: How many to draw; all candidates when there are fewer.
 * :return: The products drawn.
 */
function drawProducts(rng: Rng, candidates: DemoProduct[], count: number): DemoProduct[] {
  return candidates
    .map((p) => ({ p, key: rng() ** (1 / p.trip_share) }))
    .sort((a, b) => b.key - a.key)
    .slice(0, count)
    .map(({ p }) => p);
}

/**
 * Whether an hour of a day ends before now.
 *
 * :param day: An Amsterdam day.
 * :param hour: An Amsterdam hour.
 * :param now: A UTC timestamp without fractions of a second.
 * :return: True when the hour's last minute starts before now.
 */
const endsBefore = (day: string, hour: number, now: string) => toUtcIso(day, hour, 59) < now;

/**
 * The time of a trip, never after now.
 *
 * On today, only hours that end before now are drawn; when the member has no weight in those, the last of them
 * is used.
 *
 * :param day: The Amsterdam day of the trip; today only when its first hour ends before now.
 * :param hours: The member's hour weights.
 * :return: The UTC timestamp.
 */
function tripTime(rng: Rng, day: string, hours: number[], today: string, now: string): string {
  let weights = hours;
  if (day === today) {
    const before = hours.map((_, hour) => endsBefore(day, hour, now));
    weights = hours.map((w, hour) => (before[hour] ? w : 0));
    if (!weights.some((w) => w > 0)) weights = before.map((ok, hour) => (ok && !before[hour + 1] ? 1 : 0));
  }
  return toUtcIso(day, weighted(rng, weights), int(rng, 0, 59));
}

/**
 * Offers on the demo user's regular products that are most often on Bonus.
 *
 * :param bought: The days the demo user bought each product in the last year, by webshop id.
 * :return: The offers by webshop id.
 */
function offersFor(products: DemoProduct[], bought: Map<number, Set<string>>): Record<number, MockOffer> {
  const regular = products
    .filter((p) => !p.weighed && (bought.get(p.webshop_id)?.size ?? 0) >= OFFER_MIN_DAYS)
    .sort((a, b) => b.bonus_share - a.bonus_share || b.trip_share - a.trip_share)
    .slice(0, OFFERS.length);
  return Object.fromEntries(regular.map((p, i) => [p.webshop_id, OFFERS[i](p.title, p.prices.at(-1)![1])]));
}

/**
 * Generate the demo's database from a pattern file.
 *
 * The history ends on today, before now. The same pattern, today, seed and now always give the same data.
 *
 * :param pattern: The pattern file.
 * :param today: The Amsterdam day the history ends on (YYYY-MM-DD).
 * :param seed: Seeds the random generator.
 * :param now: The current time as an ISO timestamp on today in Amsterdam; 12:00 UTC on today without one.
 * :return: A complete database, logged in as the demo user.
 */
export function generateDemo(pattern: DemoPattern, today: string, seed = 1, now = `${today}T12:00:00Z`): MockDb {
  const rng = mulberry32(seed);
  now = new Date(now).toISOString().replace(/\.\d+Z$/, "Z");
  // Just after midnight no hour of today has ended, so the last trip can only be on the day before.
  const lastTripDay = endsBefore(today, 0, now) ? today : addDays(today, -1);
  const products = pattern.products.filter((p) => p.prices.length > 0);
  // The pattern counts days from the day it was written; the demo counts from the pattern's last trip, so that
  // trip falls on today and the products bought up to it can be bought up to today.
  const offset = products.length ? Math.min(...products.map((p) => p.last_days_ago)) : 0;
  const historyDays = pattern.history_days - offset;
  const start = addDays(today, -historyDays);

  const taken = new Set([favourite(pattern.trips.weekday)]);
  const members: Member[] = MEMBERS.map(({ name, size, platform }, index) => ({
    id: uuid(rng),
    name,
    platform,
    products: index === 0 ? products : products.filter(() => rng() < OTHER_PRODUCT_SHARE),
    weekday: index === 0 ? pattern.trips.weekday : otherWeekdays(rng, pattern.trips.weekday, taken),
    hour: index === 0 ? pattern.trips.hour : otherHours(rng, pattern.trips.hour),
    size,
    store: pick(rng, STORES),
  }));

  const db: MockDb = {
    now,
    viewer: members[0].id,
    users: members.map((m) => ({ id: m.id, email: `${m.name.toLowerCase()}@example.com`, display_name: m.name })),
    taxonomy: structuredClone(pattern.taxonomy),
    products: [],
    receipts: [],
    lines: [],
    groups: [],
    overrides: [],
    ahAccounts: Object.fromEntries(
      members.map((m): [string, AhAccount] => [
        m.id,
        {
          status: "ok",
          platform: m.platform,
          last_sync_at: now,
          last_sync_error: null,
          last_sync_warning: null,
          sync: { state: "idle", done: 0, total: null },
          login_urls: LOGIN_URLS,
        },
      ]),
    ),
    households: [
      {
        id: uuid(rng),
        name: HOUSEHOLD_NAME,
        members: members.map((m, index) => ({
          user_id: m.id,
          display_name: m.name,
          role: index === 0 ? "owner" : "member",
          joined_at: `${addDays(start, index)}T10:00:00Z`,
        })),
      },
    ],
    invites: [],
    anomalies: [],
    budgets: {},
    inflation: null,
    depositReturns: [],
    depositTrackedSince: start,
    productExtras: {},
  };

  const productById = new Map<number, Product>();
  for (const p of products) {
    const product: Product = {
      webshop_id: p.webshop_id,
      hq_id: p.hq_id,
      title: p.title,
      brand: p.brand,
      sales_unit_size: p.sales_unit_size,
      image_url: p.image_url,
      category_path: p.taxonomy_id === null ? [] : pathOf(db, p.taxonomy_id),
      category_estimated: false,
      estimated_from: null,
    };
    productById.set(p.webshop_id, product);
    db.products.push(product);
    if (p.facts) db.productExtras![p.webshop_id] = { facts: structuredClone(p.facts), today: null, personal_offer: null };
  }

  const trips = members
    .flatMap((member) =>
      tripDays(rng, member.weekday, pattern.trips.per_week, start, today, lastTripDay).map((day) => ({
        member,
        day,
        at: tripTime(rng, day, member.hour, today, now),
      })),
    )
    .sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));

  const dayOf = new Map<number, string>();
  let lineId = 1;
  const placeholder = { key: "unknown", kind: "unknown" as const, name: "", color: null, rest: false };

  function productLine(receiptId: number, userId: string, at: string, ago: number, p: DemoProduct): Line {
    const price = priceAt(p, ago);
    const weight = p.weighed ? (p.weights.length ? pick(rng, p.weights) : 1) : null;
    const quantity = p.weighed || !p.quantities.length ? 1 : p.quantities[weighted(rng, p.quantities.map(([, share]) => share))][0];
    const amount = Math.round(price * (weight ?? quantity));
    const bonus = rng() < p.bonus_share;
    const discount = bonus ? -Math.max(1, Math.round(amount * p.bonus_off)) : 0;
    const unit = weight !== null ? "KG" : null;
    return {
      id: lineId++,
      receipt_id: receiptId,
      user_id: userId,
      purchased_at: at,
      group: placeholder,
      drill_path: [],
      category_estimated: false,
      excluded: false,
      hq_id: p.hq_id,
      webshop_id: p.webshop_id,
      name: p.name,
      title: p.title,
      image_url: p.image_url,
      quantity,
      weight_amount: weight,
      weight_unit: unit,
      ...priced({
        quantity,
        weight_amount: weight,
        weight_unit: unit,
        // AH sends a price only for weighed lines and lines of other than one item.
        unit_price_cents: weight !== null || quantity !== 1 ? price : null,
        amount_cents: amount,
        sales_unit_size: p.sales_unit_size,
      }),
      discount_share_cents: discount,
      net_cents: amount + discount,
      deposit_cents: p.deposit_cents * quantity,
      discount_flag: bonus ? "B" : null,
      category_path: productById.get(p.webshop_id)!.category_path,
    };
  }

  function unknownLine(receiptId: number, userId: string, at: string): Line {
    const [hq, name] = pick(rng, UNKNOWN_ITEMS);
    const amount = int(rng, 99, 999);
    return {
      id: lineId++,
      receipt_id: receiptId,
      user_id: userId,
      purchased_at: at,
      group: placeholder,
      drill_path: [],
      category_estimated: false,
      excluded: false,
      hq_id: hq,
      webshop_id: null,
      name,
      title: null,
      image_url: null,
      quantity: 1,
      weight_amount: null,
      weight_unit: null,
      ...priced({ quantity: 1, weight_amount: null, weight_unit: null, unit_price_cents: null, amount_cents: amount, sales_unit_size: null }),
      discount_share_cents: 0,
      net_cents: amount,
      deposit_cents: 0,
      discount_flag: null,
      category_path: [],
    };
  }

  for (const { member, day, at } of trips) {
    const receiptId = db.receipts.length + 1;
    const ago = daysBetween(day, today) + offset;
    const size = Math.max(1, Math.round(pick(rng, pattern.trips.sizes) * member.size));
    let unknown = 0;
    for (let i = 0; i < size; i++) if (rng() < pattern.unknown_line_share) unknown++;
    const candidates = member.products.filter((p) => p.last_days_ago <= ago && ago <= p.first_days_ago);
    const lines = drawProducts(rng, candidates, size - unknown).map((p) => productLine(receiptId, member.id, at, ago, p));
    for (let i = 0; i < unknown; i++) lines.push(unknownLine(receiptId, member.id, at));
    if (lines.length === 0) continue;
    db.lines.push(...lines);
    dayOf.set(receiptId, day);
    const receipt: Receipt = {
      id: receiptId,
      user_id: member.id,
      purchased_at: at,
      store: rng() < USUAL_STORE_SHARE ? member.store : pick(rng, STORES),
      total_cents: sum(lines.map((l) => l.net_cents + l.deposit_cents)),
      discount_total_cents: sum(lines.map((l) => l.discount_share_cents)),
      stamps_cents: 0,
      line_count: lines.length,
      excluded: false,
      tags: [],
    };
    db.receipts.push(receipt);
    if (rng() < pattern.deposit_return_share) {
      db.depositReturns.push({ user_id: member.id, at, cents: BOTTLE_CENTS * int(rng, 1, 12) });
    }
  }

  db.anomalies = findings(db, pattern, today, historyDays, dayOf);
  db.habits = demoHabits(db, db.viewer!, today);
  const yearStart = addDays(today, -364);
  const boughtDays = new Map<number, Set<string>>();
  for (const l of db.lines) {
    const day = dayOf.get(l.receipt_id)!;
    if (l.user_id !== db.viewer || l.webshop_id === null || day < yearStart) continue;
    boughtDays.set(l.webshop_id, (boughtDays.get(l.webshop_id) ?? new Set()).add(day));
  }
  db.offers = offersFor(products, boughtDays);
  return db;
}

/**
 * What the demo user's purchases show: at most one finding of each kind about products.
 *
 * The rules follow the backend's findings in a simpler form, and look at the whole history up to today.
 *
 * :param historyDays: Days from the start of the history to today.
 * :param dayOf: The Amsterdam day of each receipt.
 * :return: The findings: a price rise, a switch, a lapsed staple and a new regular, each when there is one.
 */
function findings(
  db: MockDb,
  pattern: DemoPattern,
  today: string,
  historyDays: number,
  dayOf: Map<number, string>,
): Finding[] {
  const bought = new Map<number, Bought[]>();
  for (const l of db.lines) {
    if (l.user_id !== db.viewer || l.webshop_id === null) continue;
    const day = dayOf.get(l.receipt_id)!;
    const list = bought.get(l.webshop_id) ?? [];
    list.push({
      day,
      ago: daysBetween(day, today),
      price: l.shelf_price_cents!,
      units: l.weight_amount ?? l.quantity,
      net: l.net_cents,
    });
    bought.set(l.webshop_id, list);
  }
  const products = pattern.products.filter((p) => bought.has(p.webshop_id));
  const unit = (p: DemoProduct) => (p.weighed ? "kg" : "item") as "kg" | "item";
  const out: Finding[] = [];

  const rises = products.flatMap((p) => {
    const found = priceRise(bought.get(p.webshop_id)!, p.weighed);
    return found ? [{ ...found, webshop_id: p.webshop_id, title: p.title, unit: unit(p) }] : [];
  });
  const rise = most(rises, (f) => f.yearly_extra_cents);
  if (rise) out.push({ kind: "price_rise", ...rise, before_size: null, now_size: null, now_pack_cents: null });

  const lapsed = products.flatMap((p) => {
    const found = lapsedStaple(bought.get(p.webshop_id)!);
    return found ? [{ p, ...found }] : [];
  });
  const switches = lapsed.flatMap(({ p, last }) => {
    const found = replacement(p, last, products, bought);
    return found ? [found] : [];
  });
  const switched = most(switches, (f) => Math.abs(f.monthly_change_cents));
  if (switched) out.push(switched);
  const stopped = most(
    lapsed.filter(({ p }) => p.webshop_id !== switched?.from_webshop_id),
    ({ spent }) => spent,
  );
  if (stopped) {
    out.push({
      kind: "staple_lapsed",
      webshop_id: stopped.p.webshop_id,
      title: stopped.p.title,
      usual_days: stopped.usualDays,
      last_bought: stopped.last.day,
    });
  }

  const fresh = most(
    products.flatMap((p) => {
      const found = newRegular(bought.get(p.webshop_id)!, historyDays);
      return found ? [{ p, ...found }] : [];
    }),
    ({ spent }) => spent,
  );
  if (fresh) {
    out.push({
      kind: "new_regular",
      webshop_id: fresh.p.webshop_id,
      title: fresh.p.title,
      times: fresh.times,
      weeks_window: NEW_REGULAR_DAYS / 7,
      spent_cents: fresh.spent,
    });
  }
  return out;
}

/** The item with the highest score; the first of equals. */
function most<T>(items: T[], score: (item: T) => number): T | undefined {
  return items.reduce<T | undefined>((best, item) => (best === undefined || score(item) > score(best) ? item : best), undefined);
}

/** One purchase per day, oldest first. */
function byDay(buys: Bought[]): Bought[] {
  return buys.filter((b, i) => i === buys.length - 1 || buys[i + 1].day !== b.day);
}

/**
 * A rise of the shelf price in the last RISE_DAYS days to a level not paid in the year before.
 *
 * :param buys: The purchases, oldest first.
 * :return: The usual and new price and what the rise costs a year, or null.
 */
function priceRise(buys: Bought[], weighed: boolean) {
  const latest = buys[buys.length - 1];
  let before = buys.length - 1;
  while (before >= 0 && buys[before].price === latest.price) before--;
  if (before < 0 || buys[before + 1].ago > RISE_DAYS) return null;
  const year = buys.slice(0, before + 1).filter((b) => b.ago <= latest.ago + 365);
  if (byDay(year).length < 3 || year.some((b) => b.price >= latest.price)) return null;
  const recent = year.filter((b) => b.ago <= buys[before + 1].ago + 180);
  const usual = Math.round(median((recent.length ? recent : year.slice(-3)).map((b) => b.price)));
  const yearly = Math.round((latest.price - usual) * sum(year.map((b) => b.units)));
  if (latest.price < usual * 1.1 || latest.price - usual < (weighed ? 20 : 10) || yearly < 500) return null;
  return {
    before_cents: usual,
    now_cents: latest.price,
    months_high: Math.min(12, Math.max(1, Math.round((year[0].ago - latest.ago) / 30))),
    yearly_extra_cents: yearly,
  };
}

/**
 * A product bought often that has not been bought for a while, overdue at most LAPSED_DAYS days.
 *
 * :param buys: The purchases, oldest first.
 * :return: The last purchase, the usual days between purchases and the spend in the 180 days up to the last, or
 *     null.
 */
function lapsedStaple(buys: Bought[]): { last: Bought; usualDays: number; spent: number } | null {
  const days = byDay(buys);
  const last = days[days.length - 1];
  const recent = days.filter((b) => b.ago <= last.ago + 180);
  if (days[0].ago - last.ago < 120 || recent.length < 6) return null;
  const gap = median(recent.slice(1).map((b, i) => recent[i].ago - b.ago));
  const due = last.ago - Math.max(3 * gap, 42);
  if (gap > 21 || due <= 0 || due > LAPSED_DAYS) return null;
  const spent = sum(buys.filter((b) => b.ago <= last.ago + 180).map((b) => b.net));
  return { last, usualDays: Math.round(gap), spent };
}

/**
 * Another product of the same category that took a lapsed staple's place: first bought at most 30 days before
 * the staple's last purchase and bought on at least 2 days.
 *
 * :param last: The staple's last purchase.
 * :return: The switch, or null when none took its place or the change is under 1 euro a month.
 */
function replacement(
  staple: DemoProduct,
  last: Bought,
  products: DemoProduct[],
  bought: Map<number, Bought[]>,
): Extract<Finding, { kind: "switched" }> | null {
  const taking = products.filter((p) => {
    const buys = bought.get(p.webshop_id)!;
    return (
      p !== staple &&
      p.taxonomy_id !== null &&
      p.taxonomy_id === staple.taxonomy_id &&
      p.weighed === staple.weighed &&
      buys[0].ago <= last.ago + 30 &&
      byDay(buys).length >= 2
    );
  });
  const newer = most(taking, (p) => byDay(bought.get(p.webshop_id)!).filter((b) => b.ago < last.ago).length);
  if (!newer) return null;
  const old = bought.get(staple.webshop_id)!.filter((b) => b.ago <= last.ago + 180);
  const from = Math.round(median(old.map((b) => b.price)));
  const to = Math.round(median(bought.get(newer.webshop_id)!.map((b) => b.price)));
  const monthly = Math.round(((to - from) * sum(old.map((b) => b.units))) / 6);
  if (Math.abs(monthly) < 100) return null;
  return {
    kind: "switched",
    from_webshop_id: staple.webshop_id,
    from_title: staple.title,
    to_webshop_id: newer.webshop_id,
    to_title: newer.title,
    unit: staple.weighed ? "kg" : "item",
    from_cents: from,
    to_cents: to,
    monthly_change_cents: monthly,
  };
}

/**
 * A product first bought in the last NEW_REGULAR_DAYS days, on at least 4 days, for at least 8 euros, by a user
 * whose history goes back at least 120 days before.
 *
 * :param buys: The purchases, oldest first.
 * :return: The days bought and the spend, or null.
 */
function newRegular(buys: Bought[], historyDays: number): { times: number; spent: number } | null {
  const first = buys[0];
  if (first.ago > NEW_REGULAR_DAYS || historyDays - first.ago < 120) return null;
  const window = buys.filter((b) => b.ago > first.ago - NEW_REGULAR_DAYS);
  const times = byDay(window).length;
  const spent = sum(window.map((b) => b.net));
  return times >= 4 && spent >= 800 ? { times, spent } : null;
}
