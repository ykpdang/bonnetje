import type { HabitFollowUps, HabitItem, HabitRhythm, HabitSmallTrips, HabitStaple, Habits, HabitWeeks } from "../api/types";
import { formatEuro, formatNumber, formatWeekdayName, formatWholeEuro } from "./format";

/** Texts for the shopping habits. Each sentence gives a count or a comparison, so it reads as a fact, not a verdict. */

/** vue-i18n's t, with the count that picks a plural form. */
export type Translate = (key: string, named?: Record<string, unknown>, plural?: number) => string;

/** A share as "n in 10", for example 0.38 as 4. */
export const inTen = (share: number) => Math.round(share * 10);

/** A whole percentage, for example 0.097 as "10%". */
const percent = (share: number) => `${Math.round(share * 100)}%`;

/** A number with at most one decimal, for example 4.12 as "4.1". */
const oneDecimal = (n: number) => formatNumber(Math.round(n * 10) / 10);

/** How often a staple is bought, for example "about every 5 days". */
function every(days: number | null, t: Translate): string {
  if (days === null) return t("habits.often");
  const n = Math.max(1, Math.round(days));
  return t("habits.every", { n }, n);
}

/** An item's name for the middle of a sentence: a subcategory starts with a small letter, a product's title keeps its own. */
export function itemName(item: Pick<HabitItem, "key" | "name">): string {
  return item.key.startsWith("category:") ? item.name.charAt(0).toLowerCase() + item.name.slice(1) : item.name;
}

/** The sentence about a staple, for example "You bought Halfvolle melk on 58 trips …, always one at a time, about every 5 days." */
export function stapleText(s: HabitStaple, t: Translate): string {
  const values = { name: itemName(s), trips: s.trips, every: every(s.days_apart, t) };
  return t(s.single_share >= 1 ? "habits.staples.always" : "habits.staples.mostly", values);
}

/** The sentences about follow-up trips after a big shop, without the items. */
export function followUpText(f: HabitFollowUps, h: Pick<Habits, "big_shop_cents" | "follow_up_hours">, t: Translate): string[] {
  // Big shops exist only when the big-shop amount is known.
  if (h.big_shop_cents === null) return [];
  const out = [
    t("habits.followUps.share", {
      amount: formatWholeEuro(h.big_shop_cents),
      hours: h.follow_up_hours,
      n: inTen(f.share),
      followed: f.followed,
      total: f.big_shops,
    }),
  ];
  if (f.other_share !== null) {
    const fewer = inTen(f.share) < inTen(f.other_share);
    out.push(t(fewer ? "habits.followUps.othersMore" : "habits.followUps.others", { n: inTen(f.other_share) }));
  }
  if (f.average_cents !== null) out.push(t("habits.followUps.average", { amount: formatEuro(f.average_cents) }));
  return out;
}

const weeksValues = (w: HabitWeeks) => ({
  trips: oneDecimal(w.trips_per_week),
  days: oneDecimal(w.days_per_week),
  amount: formatWholeEuro(w.spend_per_week_cents),
});

const DAY_MS = 86_400_000;

/** The number of weeks the rhythm compares, from its first and last day. */
export const rhythmWeeks = (r: HabitRhythm) =>
  Math.round(((Date.parse(r.now.end) - Date.parse(r.now.start)) / DAY_MS + 1) / 7);

/** The sentences about the big-shop day and the trips per week, now and a year earlier. */
export function rhythmText(r: HabitRhythm, t: Translate): string[] {
  const out: string[] = [];
  if (r.big_shop_weekday !== null) {
    out.push(
      t("habits.rhythm.bigDay", {
        day: formatWeekdayName(r.big_shop_weekday),
        count: r.big_shop_day_count,
        total: r.big_shops,
      }),
    );
  }
  out.push(t("habits.rhythm.now", weeksValues(r.now)));
  if (r.year_before) out.push(t("habits.rhythm.before", weeksValues(r.year_before)));
  return out;
}

/** The sentences about small trips. */
export function smallTripsText(s: HabitSmallTrips, h: Pick<Habits, "small_trip_cents">, t: Translate): string[] {
  if (h.small_trip_cents === null) return [];
  const out = [
    t(
      "habits.small.text",
      {
        n: s.trips,
        amount: formatWholeEuro(h.small_trip_cents),
        spent: formatWholeEuro(s.spent_cents),
        share: percent(s.share_of_spend),
      },
      s.trips,
    ),
  ];
  if (s.trips > 0) {
    out.push(t("habits.small.trips", { share: percent(s.share_of_trips), perWeek: oneDecimal(s.per_week) }));
    if (s.treat_share !== null) out.push(t("habits.small.treats", { share: percent(s.treat_share) }));
  }
  return out;
}

/**
 * The one habit worth a line on the overview: the first staple to buy two of,
 * else what is bought after big shops.
 *
 * :return: the sentence, or null when neither is known.
 */
export function habitHeadline(h: Habits, t: Translate): string | null {
  const staple = h.staples[0];
  if (staple) return t("habits.line.staple", { name: itemName(staple), trips: staple.trips });
  const items = h.follow_ups?.items ?? [];
  if (items.length) {
    return t("habits.line.followUps", { hours: h.follow_up_hours, items: items.map(itemName).join(", ") });
  }
  return null;
}

/** Whether the habits have anything to show. */
export const hasHabits = (h: Habits) =>
  h.staples.length > 0 || h.follow_ups !== null || h.rhythm !== null || (h.small_trips?.trips ?? 0) > 0;
