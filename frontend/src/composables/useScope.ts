import { computed, readonly, ref, watch, type Ref } from "vue";
import { useRoute, useRouter, type LocationQuery, type LocationQueryValue } from "vue-router";
import type { ApiError } from "../api/client";
import { isDay, parseRange, periodFor, shiftPeriod, type Period, type PeriodKind, type ViewKind } from "../lib/periods";
import { useToday } from "./useToday";

const KINDS: readonly PeriodKind[] = ["week", "month", "year"];
const HOUSEHOLD_PREFIX = "household:";
const NOT_FOUND = 404;

const scopeWasReset = ref(false);

/** The scope that shows a household's combined spending. */
export const householdScope = (id: string) => `${HOUSEHOLD_PREFIX}${id}`;

/** The household id of a scope, or null for `me` and anything else. */
export function householdIdOf(scope: string): string | null {
  return scope.startsWith(HOUSEHOLD_PREFIX) && scope.length > HOUSEHOLD_PREFIX.length
    ? scope.slice(HOUSEHOLD_PREFIX.length)
    : null;
}

function first(value: LocationQueryValue | LocationQueryValue[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v ?? null;
}

/**
 * The query keys that pick a period: `period` and `date` for a week, month or
 * year, or `period=range` with `from` and `to`.
 */
export function periodQuery(p: Period): Record<string, string> {
  return p.kind === "range" ? { period: "range", from: p.start, to: p.end } : { period: p.kind, date: p.start };
}

/** The query keys that pick a period, which a new period replaces. */
const PERIOD_KEYS = ["period", "date", "from", "to"] as const;

/**
 * Which scope (`me` or `household:<id>`) and period the page shows.
 *
 * The state lives in the URL query, so it survives reloads and can be shared.
 * The period is `period=week|month|year` with any `date` inside it, or
 * `period=range` with inclusive `from` and `to` days. Missing or invalid values
 * fall back to `month` and today; a missing scope is `me`. A scope the user
 * cannot see is replaced by `me` through `resetScope`, which the scope switcher
 * and the pages call.
 */
export function useScope() {
  const route = useRoute();
  const router = useRouter();
  const today = useToday();

  const scope = computed(() => first(route.query.scope) || "me");
  const range = computed(() => parseRange(first(route.query.from), first(route.query.to)));
  const kind = computed<ViewKind>(() => {
    const v = first(route.query.period);
    if (v === "range") return range.value ? "range" : "month";
    return KINDS.includes(v as PeriodKind) ? (v as PeriodKind) : "month";
  });
  const date = computed(() => {
    const v = first(route.query.date);
    return isDay(v) ? v : today.value;
  });
  const period = computed<Period>(() =>
    kind.value === "range" && range.value ? range.value : periodFor(kind.value as PeriodKind, date.value),
  );
  /** Changes only when the shown period does, for reloading data. */
  const periodKey = computed(() => `${period.value.kind}:${period.value.start}:${period.value.end}`);

  /** Show another period, keeping the scope and the page's other query keys. */
  function update(view: Record<string, string>) {
    const query: LocationQuery = { ...route.query, scope: scope.value };
    for (const key of PERIOD_KEYS) delete query[key];
    return router.push({ query: { ...query, ...view } });
  }

  /** Show `me` in place of a scope that does not exist (any more), and say so. */
  function resetScope() {
    scopeWasReset.value = true;
    return router.replace({ query: { ...route.query, scope: "me" } });
  }

  /** Reset the scope when the API answers a request for it with 404. */
  function resetOnNotFound(error: Ref<ApiError | null>) {
    watch(error, (e) => {
      if (e?.status === NOT_FOUND && scope.value !== "me") void resetScope();
    });
  }

  /**
   * Switch the kind. A range starts as the period shown; a week, month or year
   * leaving a range holds its first day.
   */
  function setKind(value: ViewKind) {
    if (value === "range") return update(periodQuery({ ...period.value, kind: "range" }));
    const day = kind.value === "range" ? period.value.start : date.value;
    return update({ period: value, date: day });
  }

  return {
    scope,
    kind,
    date,
    period,
    periodKey,
    /** Change only the scope, so pages whose other query keys mean something else keep them. */
    setScope: (value: string) => {
      scopeWasReset.value = false;
      return router.push({ query: { ...route.query, scope: value } });
    },
    setKind,
    /** Move `n` periods (negative goes back); a range moves by its own length. */
    step: (n: number) => update(periodQuery(shiftPeriod(period.value, n))),
    /** Show a given period. */
    jump: (p: Period) => update(periodQuery(p)),
    resetScope,
    resetOnNotFound,
  };
}

/** Clear the notice that a scope was replaced. */
export function clearScopeNotice() {
  scopeWasReset.value = false;
}

/** Whether an unknown scope was just replaced by `me`, for a notice. */
export function useScopeNotice() {
  return {
    scopeWasReset: readonly(scopeWasReset),
    dismiss: () => {
      scopeWasReset.value = false;
    },
  };
}
