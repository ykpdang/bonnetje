<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter, type RouteLocationRaw } from "vue-router";
import type { EChartsOption } from "echarts";
import type { Receipt } from "../../api/types";
import { useOverviewData } from "../../composables/useOverviewData";
import { periodQuery, useScope } from "../../composables/useScope";
import { useToday } from "../../composables/useToday";
import { averageCumulative, bucketLabel, comparisons, cumulativeByDay, periodTotal } from "../../lib/aggregate";
import { formatChange, formatDayMonth, formatEuro, formatPeriod, formatWholeEuro, type ChangeDirection } from "../../lib/format";
import { amsterdamDay, daysOf, previousPeriods, sameLastYear, shiftPeriod, type Period } from "../../lib/periods";
import EChart, { type ChartClick } from "../EChart.vue";
import StatTile from "../StatTile.vue";

/**
 * The numbers of the period above a chart. Each number picks what the chart
 * shows: the spending per category over the last periods, or the running total
 * against the comparison the number makes.
 */
const { t } = useI18n();
const router = useRouter();
const { scope } = useScope();
const today = useToday();
const { view, summary, bars, stacked, colorOf } = useOverviewData();

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/**
 * What the chart shows: "spent" the spending per category over the last
 * periods, "bonus" the bonus saved so far against the period before, and each
 * comparison the spending so far against that comparison's base.
 */
type ChartTab = "spent" | "previous" | "lastYear" | "avg6" | "avg12" | "bonus";

interface Tile {
  tab: ChartTab;
  label: string;
  value: string;
  change?: { text: string; dir: ChangeDirection };
}

/** The periods a comparison is made with. */
function basesOf(tab: ChartTab, p: Period): Period[] {
  switch (tab) {
    case "lastYear":
      return [sameLastYear(p)];
    case "avg6":
      return previousPeriods(p, 6);
    case "avg12":
      return previousPeriods(p, 12);
    default:
      return [shiftPeriod(p, -1)];
  }
}

const tiles = computed<Tile[]>(() => {
  const v = view.value;
  if (!v) return [];
  const ratios = comparisons(v.receipts, v.period, summary.value?.first_purchase_at ?? null);
  const average = (ps: Period[]) => Math.round(sum(ps.map((x) => periodTotal(v.receipts, x))) / ps.length);
  const compare = (tab: ChartTab, label: string, ratio: number | null): Tile =>
    ratio === null
      ? { tab, label, value: "—" }
      : { tab, label, value: formatEuro(average(basesOf(tab, v.period))), change: formatChange(ratio) };
  const bonus = Math.abs(sum(v.currentReceipts.map((r) => r.discount_total_cents)));
  // A range compares only with the days just before it and the same dates last year.
  const averages =
    v.period.kind === "range"
      ? []
      : [compare("avg6", t("overview.vsAvg6"), ratios.avg6), compare("avg12", t("overview.vsAvg12"), ratios.avg12)];
  return [
    { tab: "spent", label: t("overview.spent"), value: formatEuro(v.total) },
    compare("previous", t("overview.vsPrevious"), ratios.previous),
    compare("lastYear", t("overview.vsLastYear"), ratios.lastYear),
    ...averages,
    { tab: "bonus", label: t("overview.bonus"), value: formatEuro(bonus) },
  ];
});

const chosenTab = ref<ChartTab>("previous");
/** The tab in use: the chosen one, or "previous" when the period has no such number. */
const chartTab = computed<ChartTab>(() => (tiles.value.some((x) => x.tab === chosenTab.value) ? chosenTab.value : "previous"));

// ---- the running total against a comparison ----

const cumulative = computed(() => {
  const v = view.value;
  const tab = chartTab.value;
  if (!v || tab === "spent") return null;
  const p = v.period;
  const value = tab === "bonus" ? (r: Receipt) => Math.abs(r.discount_total_cents) : (r: Receipt) => r.total_cents;
  const until = today.value < p.end ? today.value : p.end;
  const current = cumulativeByDay(v.receipts, p, value, until);
  const bases = basesOf(tab, p);
  const firstPurchase = summary.value?.first_purchase_at;
  const first = firstPurchase ? amsterdamDay(firstPurchase) : null;
  const hasBase = first !== null && bases.every((b) => b.start >= first);
  const base = hasBase
    ? averageCumulative(
        bases.map((b) => cumulativeByDay(v.receipts, b, value)),
        current.length,
      )
    : null;
  const baseLabel =
    tab === "avg6" ? t("overview.avgBase6") : tab === "avg12" ? t("overview.avgBase12") : formatPeriod(bases[0]);
  const currentLabel = until < p.end ? t("overview.soFar", { period: formatPeriod(p) }) : formatPeriod(p);
  const description = !base
    ? t("overview.cumulativeAlone", { current: currentLabel })
    : t(tab === "bonus" ? "overview.cumulativeBonus" : "overview.cumulative", { current: currentLabel, base: baseLabel });
  return { labels: daysOf(p).map(formatDayMonth), current, base, currentLabel, baseLabel, description };
});

const ACCENT = "var(--color-accent)";
const BASE = "var(--color-chart-base)";

const cumulativeChart = computed<EChartsOption | null>(() => {
  const c = cumulative.value;
  if (!c) return null;
  const euros = (xs: (number | null)[]) => xs.map((x) => (x === null ? null : x / 100));
  return {
    tooltip: {
      trigger: "axis",
      valueFormatter: (value) => (value == null ? "—" : formatEuro(Math.round(Number(value) * 100))),
    },
    grid: { left: 56, right: 12, top: 12, bottom: 28 },
    xAxis: { type: "category", data: c.labels, boundaryGap: false },
    yAxis: { type: "value", splitNumber: 3, axisLabel: { formatter: (value: number) => formatWholeEuro(value * 100) } },
    series: [
      ...(c.base
        ? [
            {
              type: "line" as const,
              name: c.baseLabel,
              data: euros(c.base),
              showSymbol: false,
              itemStyle: { color: BASE },
              lineStyle: { color: BASE, width: 2, type: "dashed" as const },
              z: 1,
            },
          ]
        : []),
      {
        type: "line" as const,
        name: c.currentLabel,
        data: euros(c.current),
        showSymbol: false,
        itemStyle: { color: ACCENT },
        lineStyle: { color: ACCENT, width: 2.5 },
        areaStyle: { color: ACCENT, opacity: 0.08 },
        z: 2,
      },
    ],
  };
});

// ---- the spending per category over the last periods ----

const chart = computed<EChartsOption | null>(() => {
  const s = stacked.value;
  if (!s) return null;
  const { labels, series } = s;
  return {
    tooltip: {
      trigger: "axis",
      valueFormatter: (value) => formatEuro(Math.round(Number(value) * 100)),
    },
    legend: { type: "scroll", bottom: 0 },
    grid: { left: 56, right: 8, top: 8, bottom: 56 },
    // Clicks on the labels open the period's receipts.
    xAxis: { type: "category", data: labels, triggerEvent: true },
    yAxis: { type: "value", axisLabel: { formatter: (value: number) => formatEuro(value * 100) } },
    series: series.map((s) => ({
      type: "bar",
      stack: "total",
      name: s.key === "other" ? t("category.other") : bucketLabel(s, t),
      itemStyle: { color: colorOf.value(s.key) },
      data: s.values.map((cents) => cents / 100),
    })),
  };
});

/** The receipts of a period. */
const receiptsLink = (p: Period): RouteLocationRaw => ({
  path: "/receipts",
  query: { scope: scope.value, ...periodQuery(p), excluded: "counted" },
});

/**
 * A click on a bar segment opens that segment's category on the Products tab for
 * the bar's period. A click on a period label opens that period's receipts.
 * Segments that are no single category (the rest, deposit, stamps, adjustment) do nothing.
 */
function openChart(params: ChartClick) {
  const s = stacked.value;
  if (!s) return;
  if (params.componentType === "xAxis") {
    const bar = bars.value[s.labels.indexOf(String(params.value))];
    if (bar) void router.push(receiptsLink(bar.period));
    return;
  }
  const bar = params.dataIndex === undefined ? undefined : bars.value[params.dataIndex];
  const series = params.seriesIndex === undefined ? undefined : s.series[params.seriesIndex];
  if (bar && series && ["group", "ah", "unknown", "category"].includes(series.kind) && series.key !== "other") {
    void router.push({
      path: "/products",
      query: { scope: scope.value, group: series.key, from: bar.period.start, to: bar.period.end },
    });
  }
}
</script>

<template>
  <section v-if="view" class="card min-w-0" data-test="summary">
    <h2 class="sr-only">{{ t("overview.chart") }}</h2>
    <div
      role="group"
      :aria-label="t('overview.chartChoice')"
      class="grid grid-cols-2 border-b border-line sm:grid-cols-3 lg:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]"
    >
      <StatTile
        v-for="tile in tiles"
        :key="tile.tab"
        data-test="stat"
        :label="tile.label"
        :value="tile.value"
        :change="tile.change"
        :pressed="chartTab === tile.tab"
        @select="chosenTab = tile.tab"
      />
    </div>
    <div class="px-lg pb-lg pt-[20px] md:px-xl">
      <template v-if="chartTab === 'spent'">
        <EChart v-if="chart" data-test="history-chart" :option="chart" height="280px" @click="openChart" />
        <p class="mt-sm text-[13px] text-muted">{{ t("overview.chartHint") }}</p>
      </template>
      <template v-else-if="cumulative && cumulativeChart">
        <div role="img" :aria-label="cumulative.description">
          <EChart data-test="cumulative-chart" :option="cumulativeChart" height="240px" />
        </div>
        <div class="mt-sm flex flex-wrap gap-x-[20px] gap-y-xs text-[12px] text-muted" aria-hidden="true">
          <span class="flex items-center gap-[6px]"> <span class="h-[2px] w-[16px] bg-accent" />{{ cumulative.currentLabel }} </span>
          <span v-if="cumulative.base" class="flex items-center gap-[6px]">
            <span class="w-[16px] border-t-2 border-dashed border-chart-base" />{{ cumulative.baseLabel }}
          </span>
        </div>
        <p v-if="!cumulative.base" class="mt-xs text-[13px] text-muted">{{ t("overview.noBase") }}</p>
      </template>
    </div>
  </section>
</template>
