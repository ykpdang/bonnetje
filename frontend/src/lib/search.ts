import type { Receipt } from "../api/types";
import { amsterdamDay } from "./periods";

/** The most results shown per group. */
export const GROUP_LIMIT = 5;
/** How long typing pauses before products are searched, in milliseconds. */
export const DEBOUNCE_MS = 150;
/** How many searches are remembered. */
export const RECENT_LIMIT = 6;

/** Lower case without accents, so "Crème" and "creme" match. */
export function fold(text: string): string {
  return text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .trim();
}

/** Whether every word of the query appears in the text, ignoring case and accents. */
export function matchesWords(text: string, query: string): boolean {
  const haystack = fold(text);
  const words = fold(query).split(/\s+/).filter(Boolean);
  return words.length > 0 && words.every((w) => haystack.includes(w));
}

const MONTHS = [
  ["jan", "januari", "january"],
  ["feb", "februari", "february"],
  ["mar", "maart", "march"],
  ["apr", "april"],
  ["may", "mei"],
  ["jun", "juni", "june"],
  ["jul", "juli", "july"],
  ["aug", "augustus", "august"],
  ["sep", "sept", "september"],
  ["oct", "okt", "oktober", "october"],
  ["nov", "november"],
  ["dec", "december"],
];

function monthOf(word: string): number | null {
  const w = fold(word);
  const i = MONTHS.findIndex((names) => names.includes(w));
  return i === -1 ? null : i + 1;
}

/** What a query says about a date: a month, with a day and a year when given. */
interface DateQuery {
  day: number | null;
  month: number;
  year: number | null;
}

const MIN_YEAR = 1990;
const MAX_YEAR = 2100;

/**
 * Read a date the way people type it: "14 nov", "14 november 2026", "nov",
 * "14-11", "14/11/2026" or "2026-11-14".
 *
 * :return: the parts, or null when the text is not a date.
 */
export function parseDateQuery(text: string): DateQuery | null {
  const q = fold(text);
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(q);
  if (iso) return validDate(Number(iso[3]), Number(iso[2]), Number(iso[1]));
  const monthOnly = /^([a-z]+)(?:\s+(\d{4}))?$/.exec(q);
  if (monthOnly) {
    const month = monthOf(monthOnly[1]);
    return month === null ? null : validDate(null, month, monthOnly[2] ? Number(monthOnly[2]) : null);
  }
  const full = /^(\d{1,2})\s*[\s\-/.]\s*([a-z]+|\d{1,2})(?:\s*[\s\-/.]\s*(\d{4}))?$/.exec(q);
  if (!full) return null;
  const month = /^\d+$/.test(full[2]) ? Number(full[2]) : monthOf(full[2]);
  if (month === null) return null;
  return validDate(Number(full[1]), month, full[3] ? Number(full[3]) : null);
}

function validDate(day: number | null, month: number, year: number | null): DateQuery | null {
  if (month < 1 || month > 12) return null;
  if (day !== null && (day < 1 || day > 31)) return null;
  if (year !== null && (year < MIN_YEAR || year > MAX_YEAR)) return null;
  return { day, month, year };
}

/**
 * Read an amount such as "27,80", "27.80", "€ 27,80" or "27" as cents.
 *
 * :return: the cents and whether the cents were typed; null when the text is not an amount.
 */
export function parseAmount(text: string): { cents: number; exact: boolean } | null {
  const m = /^€?\s*(\d{1,6})(?:[.,](\d{1,2}))?$/.exec(text.trim());
  if (!m) return null;
  const euros = Number(m[1]);
  if (m[2] === undefined) return { cents: euros * 100, exact: false };
  return { cents: euros * 100 + Number(m[2].padEnd(2, "0")), exact: true };
}

/** Whether a receipt matches a date, a total or a store name in the query. */
export function receiptMatches(receipt: Receipt, query: string): boolean {
  const date = parseDateQuery(query);
  if (date) {
    const day = amsterdamDay(receipt.purchased_at);
    const [y, m, d] = day.split("-").map(Number);
    return m === date.month && (date.day === null || d === date.day) && (date.year === null || y === date.year);
  }
  const amount = parseAmount(query);
  if (amount) {
    return amount.exact
      ? receipt.total_cents === amount.cents
      : receipt.total_cents >= amount.cents && receipt.total_cents < amount.cents + 100;
  }
  return receipt.store !== null && matchesWords(receipt.store, query);
}

/** The newest receipts that match, up to the limit. */
export function searchReceipts(receipts: readonly Receipt[], query: string, limit = GROUP_LIMIT): Receipt[] {
  const found: Receipt[] = [];
  const newestFirst = [...receipts].sort((a, b) => b.purchased_at.localeCompare(a.purchased_at));
  for (const r of newestFirst) {
    if (found.length >= limit) break;
    if (receiptMatches(r, query)) found.push(r);
  }
  return found;
}

/** Entries that match the query: those whose name starts a word first, then the rest. */
export function searchNamed<T extends { name: string }>(entries: readonly T[], query: string, limit = GROUP_LIMIT): T[] {
  const words = fold(query);
  const matching = entries.filter((e) => matchesWords(e.name, query));
  const starts = (e: T) => fold(e.name).split(/[\s,&/-]+/).some((w) => w.startsWith(words)) || fold(e.name).startsWith(words);
  return [...matching.filter(starts), ...matching.filter((e) => !starts(e))].slice(0, limit);
}

/**
 * Add a search to the remembered ones: newest first, no repeats (ignoring
 * case), at most `RECENT_LIMIT`.
 */
export function rememberSearch(recent: readonly string[], query: string): string[] {
  const q = query.trim();
  if (!q) return [...recent];
  return [q, ...recent.filter((r) => fold(r) !== fold(q))].slice(0, RECENT_LIMIT);
}
