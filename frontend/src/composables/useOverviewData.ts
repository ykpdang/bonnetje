import { computed, inject, provide, type ComputedRef, type InjectionKey } from "vue";
import { getLines, getReceipts, getSummary } from "../api/endpoints";
import type { Line, Receipt, Summary } from "../api/types";
import { inPeriod, stackedSeries, type StackedSeries } from "../lib/aggregate";
import { categoryColors } from "../lib/colors";
import { formatDayMonth, formatPeriod } from "../lib/format";
import { historyRange, periodFor, previousPeriods, rangeBars, shiftPeriod, type Period } from "../lib/periods";
import { useAsync } from "./useAsync";
import { useScope } from "./useScope";

/** The overview's loaded lines and receipts, split into the period shown and the one before. */
export interface OverviewView {
  scope: string;
  period: Period;
  lines: Line[];
  receipts: Receipt[];
  currentLines: Line[];
  currentReceipts: Receipt[];
  previousLines: Line[];
  /** The receipt totals of the period. */
  total: number;
}

/** What the overview's widgets share: the data, the chart's bars and one color per category. */
export interface OverviewData {
  view: ComputedRef<OverviewView | null>;
  summary: ComputedRef<Summary | null>;
  /** The chart's bars: the period and the 12 before it, or for a range its days, weeks, months or years. */
  bars: ComputedRef<{ period: Period; label: string }[]>;
  stacked: ComputedRef<{ labels: string[]; series: StackedSeries[] } | null>;
  /** One color per top-level bucket, shared by the chart and the category list. */
  colorOf: ComputedRef<(key: string) => string>;
}

const KEY: InjectionKey<OverviewData> = Symbol("overview-data");

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/**
 * Load the overview's lines and receipts for the scope and period in the URL,
 * and give them to the widgets below.
 *
 * :return: the shared data, and the loading state for the page.
 */
export function provideOverviewData() {
  const { scope, period, periodKey } = useScope();

  const data = useAsync(async () => {
    const s = scope.value;
    const p = period.value;
    const { from, to } = historyRange(p);
    const [lines, receipts] = await Promise.all([getLines(s, from, to), getReceipts(s, from, to)]);
    return { scope: s, period: p, lines, receipts };
  }, [scope, periodKey], true);
  const summary = useAsync(() => getSummary(scope.value), [scope], true);

  const view = computed<OverviewView | null>(() => {
    const d = data.data.value;
    if (!d) return null;
    const p = d.period;
    const currentReceipts = inPeriod(d.receipts, p);
    return {
      scope: d.scope,
      period: p,
      lines: d.lines,
      receipts: d.receipts,
      currentLines: inPeriod(d.lines, p),
      currentReceipts,
      previousLines: inPeriod(d.lines, shiftPeriod(p, -1)),
      total: sum(currentReceipts.map((r) => r.total_cents)),
    };
  });

  /** Whether the shown numbers belong to another scope or period than the one picked. */
  const stale = computed(() => {
    const d = data.data.value;
    if (data.loading.value) return true;
    if (!d) return false;
    const p = period.value;
    return d.scope !== scope.value || d.period.kind !== p.kind || d.period.start !== p.start || d.period.end !== p.end;
  });

  const bars = computed(() => {
    const v = view.value;
    if (!v) return [];
    if (v.period.kind !== "range") {
      return [...previousPeriods(v.period, 12).reverse(), v.period].map((p) => ({ period: p, label: formatPeriod(p) }));
    }
    return rangeBars(v.period).map((b) => ({
      period: b.period,
      label: b.unit === "day" ? formatDayMonth(b.period.start) : formatPeriod(periodFor(b.unit, b.period.start)),
    }));
  });

  const stacked = computed(() => {
    const v = view.value;
    if (!v) return null;
    const { series } = stackedSeries(
      v.lines,
      v.receipts,
      bars.value.map((b) => b.period),
    );
    return { labels: bars.value.map((b) => b.label), series };
  });

  const colorOf = computed(() => {
    const groups = new Map((view.value?.lines ?? []).map((l) => [l.group.key, l.group.color]));
    const buckets = [...groups].map(([key, color]) => ({ key, color }));
    return categoryColors(buckets, stacked.value?.series.map((s) => s.key) ?? []);
  });

  const shared: OverviewData = { view, summary: computed(() => summary.data.value), bars, stacked, colorOf };
  provide(KEY, shared);
  return { ...shared, data, summaryState: summary, stale };
}

/** The data the overview page provides, for one of its widgets. */
export function useOverviewData(): OverviewData {
  const found = inject(KEY);
  if (!found) throw new Error("useOverviewData is used outside the overview");
  return found;
}
