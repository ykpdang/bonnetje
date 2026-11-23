import type { HabitFollowUps, HabitItem, HabitRhythm, Habits, HabitSmallTrips, HabitStaple, HabitWeeks, Line } from "../api/types";
import { amsterdamDay } from "../lib/periods";
import type { MockDb } from "../mocks/db";
import { addDays, daysBetween, median, toUtcIso, weekday } from "../mocks/generate";

/**
 * The demo user's shopping habits, worked out from the generated receipts as the backend's habits do
 * (bonnetje.insights.habits), with the same thresholds.
 *
 * Receipts of the user less than TRIP_MINUTES apart are one trip. A big shop is a trip of at least the
 * BIG_PERCENTILE of the trip totals in the window (not under BIG_FLOOR_CENTS); a small trip is below the
 * SMALL_PERCENTILE (not above SMALL_CENTS). A follow-up is a trip that is not a big shop within FOLLOW_UP_HOURS
 * after a big shop. Items are the deepest category of a line, or the product without one. A product is perishable
 * when its storage facts name a use-by date, or it is fresh bread, herbs, lettuce, berries or fresh juice.
 */

const WINDOW_DAYS = 365;
const TRIP_MINUTES = 60;
const BIG_PERCENTILE = 0.8;
const BIG_FLOOR_CENTS = 2500;
const BIG_MIN_TRIPS = 50;
const SMALL_PERCENTILE = 0.3;
const SMALL_CENTS = 1500;
const SMALL_MIN_TRIPS = 20;
const FOLLOW_UP_HOURS = 36;
const MIN_BIG_SHOPS = 10;
const FOLLOW_UP_MIN_TRIPS = 3;
const FOLLOW_UP_ITEMS = 3;
const BIG_DAY_MIN_SHARE = 0.3;
const STAPLE_MIN_TRIPS = 15;
const STAPLE_MIN_SMALL_TRIPS = 3;
const STAPLE_MIN_SINGLE = 0.8;
const STAPLES = 5;
const RHYTHM_WEEKS = 13;
const RHYTHM_MIN_WEEKS = 12;
/** A staple is left out when at least this share of its lines are perishable. */
const USE_BY_SHARE = 0.5;
const YEAR_DAYS = 364;
const HOUR_MS = 3_600_000;

const USE_BY_TEXT = "te gebruiken tot";
const BAKERY = "Bakkerij";
const FRESH_BREAD_WORDS = ["brood", "bol", "croissant", "focaccia", "pistolet", "baguette", "ciabatta", "flatbread", "krentenbol", "appelflap", "taart"];
const FRESH_LEAVES = new Set(["verse kruiden", "sla", "aardbeien", "blauwe bessen", "frambozen"]);
const TREAT_TOPS = new Set([
  "Koek, snoep, chocolade",
  "Borrel, chips, snacks",
  "Tussendoortjes",
  "Frisdrank, sappen, water",
  "Bier, wijn, aperitieven",
]);
const TREAT_LEAVES = new Set(["IJskoffie", "Verse en afbakcroissants", "Luxe toetjes", "Roomijs pints"]);

interface Trip {
  start: number;
  day: string;
  total: number;
  big: boolean;
  small: boolean;
}

/** The trips of the window, their lines, and the follow-ups of each settled trip. */
interface Window {
  start: string;
  end: string;
  allTrips: Trip[];
  trips: Trip[];
  bigCents: number | null;
  smallCents: number | null;
  linesOf: Map<Trip, Line[]>;
  followUps: Map<Trip, Trip[]>;
}

/** The item a line counts toward: its deepest category, else the product. */
function itemOf(line: Line): [string, string] {
  const leaf = line.category_path.at(-1);
  if (leaf) return [`category:${leaf.id}`, leaf.name];
  const name = line.title ?? line.name;
  return line.webshop_id !== null ? [`product:${line.webshop_id}`, name] : [`hq:${line.hq_id}`, name];
}

function perishable(line: Line, useBy: Set<number>): boolean {
  if (line.webshop_id !== null && useBy.has(line.webshop_id)) return true;
  if (!line.category_path.length) return false;
  const top = line.category_path[0].name;
  const leaf = line.category_path.at(-1)!.name.toLowerCase();
  if (top === BAKERY && !leaf.startsWith("bak") && FRESH_BREAD_WORDS.some((w) => leaf.includes(w))) return true;
  return FRESH_LEAVES.has(leaf) || leaf.includes("(vers)");
}

const isTreat = (line: Line) =>
  line.category_path.length > 0 &&
  (TREAT_TOPS.has(line.category_path[0].name) || TREAT_LEAVES.has(line.category_path.at(-1)!.name));

/** The nearest-rank percentile of a sorted, non-empty list. */
const percentile = (sorted: number[], share: number) => sorted[Math.max(Math.ceil(share * sorted.length), 1) - 1];

/** The product bought on the most trips per item, with its newest title. */
function examples(flat: [string, Line, Trip][]): Map<string, [number | null, string]> {
  const trips = new Map<string, Map<string, Set<Trip>>>();
  const titles = new Map<string, [number | null, string]>();
  for (const [key, line, trip] of flat) {
    const product = line.webshop_id !== null ? `w${line.webshop_id}` : `h${line.hq_id}`;
    const products = trips.get(key) ?? new Map<string, Set<Trip>>();
    products.set(product, (products.get(product) ?? new Set()).add(trip));
    trips.set(key, products);
    titles.set(product, [line.webshop_id, line.title ?? line.name]);
  }
  const out = new Map<string, [number | null, string]>();
  for (const [key, products] of trips) {
    const best = [...products].sort(([a, x], [b, y]) => y.size - x.size || (b > a ? 1 : b < a ? -1 : 0))[0][0];
    out.set(key, titles.get(best)!);
  }
  return out;
}

function buildWindow(db: MockDb, userId: string, end: string): Window {
  const start = addDays(end, -(WINDOW_DAYS - 1));
  const upper = Date.parse(toUtcIso(addDays(end, 1), 0, 0));
  const receipts = db.receipts
    .filter((r) => r.user_id === userId && !r.excluded && r.total_cents > 0)
    .sort((a, b) => a.purchased_at.localeCompare(b.purchased_at) || a.id - b.id);
  const allTrips: Trip[] = [];
  const tripOf = new Map<number, Trip>();
  let last = -Infinity;
  for (const r of receipts) {
    const at = Date.parse(r.purchased_at);
    if (!allTrips.length || at - last >= TRIP_MINUTES * 60_000) {
      allTrips.push({ start: at, day: amsterdamDay(r.purchased_at), total: 0, big: false, small: false });
    }
    const trip = allTrips[allTrips.length - 1];
    trip.total += r.total_cents;
    tripOf.set(r.id, trip);
    last = at;
  }
  const trips = allTrips.filter((t) => t.day >= start && t.day <= end);
  const totals = trips.map((t) => t.total).sort((a, b) => a - b);
  const bigCents = totals.length >= BIG_MIN_TRIPS ? Math.max(BIG_FLOOR_CENTS, percentile(totals, BIG_PERCENTILE)) : null;
  const smallCents = totals.length >= SMALL_MIN_TRIPS ? Math.min(SMALL_CENTS, percentile(totals, SMALL_PERCENTILE)) : null;
  for (const t of trips) {
    t.big = bigCents !== null && t.total >= bigCents;
    t.small = smallCents !== null && t.total < smallCents;
  }
  const linesOf = new Map<Trip, Line[]>(trips.map((t) => [t, []]));
  for (const line of db.lines) {
    const trip = line.user_id === userId ? tripOf.get(line.receipt_id) : undefined;
    if (trip) linesOf.get(trip)?.push(line);
  }
  const followUps = new Map<Trip, Trip[]>();
  trips.forEach((trip, index) => {
    const limit = trip.start + FOLLOW_UP_HOURS * HOUR_MS;
    if (limit > upper) return;
    const found: Trip[] = [];
    for (const later of trips.slice(index + 1)) {
      if (later.start > limit) break;
      if (!later.big) found.push(later);
    }
    followUps.set(trip, found);
  });
  return { start, end, allTrips, trips, bigCents, smallCents, linesOf, followUps };
}

const followUpTrips = (w: Window) =>
  new Set([...w.followUps].flatMap(([trip, found]) => (trip.big ? found : [])));

function staples(w: Window, useBy: Set<number>): HabitStaple[] {
  const following = followUpTrips(w);
  const byItem = new Map<string, Map<Trip, Line[]>>();
  const names = new Map<string, string>();
  const flat: [string, Line, Trip][] = [];
  for (const [trip, own] of w.linesOf) {
    for (const line of own) {
      const [key, name] = itemOf(line);
      const byTrip = byItem.get(key) ?? new Map<Trip, Line[]>();
      byTrip.set(trip, [...(byTrip.get(trip) ?? []), line]);
      byItem.set(key, byTrip);
      names.set(key, name);
      flat.push([key, line, trip]);
    }
  }
  const example = examples(flat);
  const found: HabitStaple[] = [];
  for (const [key, byTrip] of byItem) {
    if (byTrip.size < STAPLE_MIN_TRIPS) continue;
    const lines = [...byTrip.values()].flat();
    if (lines.some((l) => l.category_path[0]?.name === BAKERY)) continue;
    if (lines.filter((l) => perishable(l, useBy)).length >= USE_BY_SHARE * lines.length) continue;
    const singles = [...byTrip.values()].filter(
      (own) => own.every((l) => l.weight_amount === null) && own.reduce((s, l) => s + l.quantity, 0) === 1,
    ).length;
    const singleShare = singles / byTrip.size;
    if (singleShare < STAPLE_MIN_SINGLE) continue;
    const days = [...new Set([...byTrip.keys()].map((t) => t.day))].sort();
    const gaps = days.slice(1).map((day, i) => daysBetween(days[i], day));
    const smallTrips = [...byTrip.keys()].filter((t) => t.small || following.has(t)).length;
    if (smallTrips < STAPLE_MIN_SMALL_TRIPS) continue;
    const [webshopId, title] = example.get(key)!;
    found.push({
      key,
      name: names.get(key)!,
      webshop_id: webshopId,
      title,
      trips: byTrip.size,
      units: lines.reduce((s, l) => s + (l.weight_amount === null ? l.quantity : 1), 0),
      single_share: singleShare,
      days_apart: gaps.length ? median(gaps) : null,
      big_shop_trips: [...byTrip.keys()].filter((t) => t.big).length,
      small_trips: smallTrips,
    });
  }
  found.sort((a, b) => b.small_trips - a.small_trips || b.trips - a.trips || a.name.localeCompare(b.name));
  return found.slice(0, STAPLES);
}

function followUps(w: Window, useBy: Set<number>): HabitFollowUps | null {
  const settled = [...w.followUps.keys()];
  const bigShops = settled.filter((t) => t.big);
  if (bigShops.length < MIN_BIG_SHOPS) return null;
  const others = settled.filter((t) => !t.big);
  const followed = bigShops.filter((t) => w.followUps.get(t)!.length > 0);
  const laterTrips = new Set(bigShops.flatMap((t) => w.followUps.get(t)!));
  const itemTrips = new Map<string, Set<Trip>>();
  const names = new Map<string, string>();
  const flat: [string, Line, Trip][] = [];
  for (const trip of bigShops) {
    const inBig = new Set(w.linesOf.get(trip)!.map((l) => itemOf(l)[0]));
    for (const later of w.followUps.get(trip)!) {
      for (const line of w.linesOf.get(later)!) {
        const [key, name] = itemOf(line);
        if (inBig.has(key) || perishable(line, useBy)) continue;
        itemTrips.set(key, (itemTrips.get(key) ?? new Set()).add(later));
        names.set(key, name);
        flat.push([key, line, later]);
      }
    }
  }
  const example = examples(flat);
  const items = [...itemTrips]
    .filter(([, found]) => found.size >= FOLLOW_UP_MIN_TRIPS)
    .map(([key, found]): HabitItem & { trips: number } => {
      const [webshopId, title] = example.get(key)!;
      return { key, name: names.get(key)!, webshop_id: webshopId, title, trips: found.size };
    })
    .sort((a, b) => b.trips - a.trips || a.name.localeCompare(b.name));
  const otherFollowed = others.filter((t) => w.followUps.get(t)!.length > 0).length;
  const later = [...laterTrips];
  return {
    big_shops: bigShops.length,
    followed: followed.length,
    share: followed.length / bigShops.length,
    other_share: others.length ? otherFollowed / others.length : null,
    average_cents: later.length ? Math.round(later.reduce((s, t) => s + t.total, 0) / later.length) : null,
    items: items.slice(0, FOLLOW_UP_ITEMS),
  };
}

function weeks(trips: Trip[], start: string, end: string, first: string): HabitWeeks {
  const inside = trips.filter((t) => t.day >= start && t.day <= end);
  const count = Math.min(RHYTHM_WEEKS, (daysBetween(start > first ? start : first, end) + 1) / 7);
  return {
    start,
    end,
    trips_per_week: inside.length / count,
    days_per_week: new Set(inside.map((t) => t.day)).size / count,
    spend_per_week_cents: Math.round(inside.reduce((s, t) => s + t.total, 0) / count),
  };
}

function rhythm(w: Window, first: string | null): HabitRhythm | null {
  if (first === null || first > addDays(w.end, -(7 * RHYTHM_MIN_WEEKS - 1))) return null;
  const start = addDays(w.end, -(7 * RHYTHM_WEEKS - 1));
  const beforeStart = addDays(start, -YEAR_DAYS);
  const yearBefore = first <= beforeStart ? weeks(w.allTrips, beforeStart, addDays(w.end, -YEAR_DAYS), first) : null;
  const bigShops = w.trips.filter((t) => t.big);
  const perDay = [0, 0, 0, 0, 0, 0, 0];
  for (const t of bigShops) perDay[weekday(t.day)]++;
  const most = Math.max(...perDay);
  const named =
    bigShops.length >= MIN_BIG_SHOPS && perDay.filter((n) => n === most).length === 1 && most >= BIG_DAY_MIN_SHARE * bigShops.length;
  return {
    big_shops: bigShops.length,
    big_shop_weekday: named ? perDay.indexOf(most) : null,
    big_shop_day_count: named ? most : 0,
    now: weeks(w.trips, start, w.end, first),
    year_before: yearBefore,
  };
}

function smallTrips(w: Window, first: string | null): HabitSmallTrips | null {
  if (!w.trips.length || w.smallCents === null) return null;
  const small = w.trips.filter((t) => t.small);
  const total = w.trips.reduce((s, t) => s + t.total, 0);
  const spent = small.reduce((s, t) => s + t.total, 0);
  const since = first !== null && first > w.start ? first : w.start;
  const count = (daysBetween(since, w.end) + 1) / 7;
  let categorised = 0;
  let treats = 0;
  for (const trip of small) {
    for (const line of w.linesOf.get(trip)!) {
      if (!line.category_path.length) continue;
      categorised += line.net_cents;
      if (isTreat(line)) treats += line.net_cents;
    }
  }
  return {
    trips: small.length,
    share_of_trips: small.length / w.trips.length,
    per_week: count > 0 ? small.length / count : 0,
    spent_cents: spent,
    share_of_spend: total > 0 ? spent / total : 0,
    average_cents: small.length ? Math.round(spent / small.length) : null,
    treat_share: categorised > 0 ? treats / categorised : null,
  };
}

/**
 * Work out one user's shopping habits over the year up to a day.
 *
 * :param userId: The user.
 * :param end: The last day of the window.
 * :return: The habits.
 */
export function demoHabits(db: MockDb, userId: string, end: string): Habits {
  const w = buildWindow(db, userId, end);
  const useBy = new Set(
    Object.entries(db.productExtras ?? {}).flatMap(([id, extras]) =>
      extras.facts?.storage.some((s) => s.toLowerCase().includes(USE_BY_TEXT)) ? [Number(id)] : [],
    ),
  );
  const first = w.allTrips.length ? w.allTrips[0].day : null;
  return {
    window_from: w.start,
    window_to: w.end,
    trips: w.trips.length,
    big_shop_cents: w.bigCents,
    small_trip_cents: w.smallCents,
    follow_up_hours: FOLLOW_UP_HOURS,
    staples: staples(w, useBy),
    follow_ups: followUps(w, useBy),
    rhythm: rhythm(w, first),
    small_trips: smallTrips(w, first),
  };
}
