<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter, type RouteLocationRaw } from "vue-router";
import { getYearReview } from "../api/endpoints";
import type { YearProduct } from "../api/types";
import AppButton from "../components/AppButton.vue";
import Banner from "../components/Banner.vue";
import ColumnLabels from "../components/ColumnLabels.vue";
import ListRow from "../components/ListRow.vue";
import Panel from "../components/Panel.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import SpendHeatmap from "../components/SpendHeatmap.vue";
import StatTile from "../components/StatTile.vue";
import { useAsync } from "../composables/useAsync";
import { periodQuery, useScope } from "../composables/useScope";
import { useStepShortcuts } from "../composables/useShortcuts";
import { useToday } from "../composables/useToday";
import { bucketLabel, listShares, unbarredCents } from "../lib/aggregate";
import { groupColor } from "../lib/colors";
import { unitPrice } from "../lib/findings";
import {
  formatChange,
  formatDayMonth,
  formatEuro,
  formatMonth,
  formatWeekday,
  type ChangeDirection,
} from "../lib/format";
import { periodFor, yearMonths, type Period } from "../lib/periods";

/** A summary of one calendar year: totals, months, top products and categories, price rises and habits. */
const { t } = useI18n();
const router = useRouter();
const { scope, period, resetOnNotFound } = useScope();

const year = computed(() => Number(period.value.start.slice(0, 4)));
const yearPeriod = computed(() => periodFor("year", `${year.value}-01-01`));

const review = useAsync(() => getYearReview(scope.value, year.value), [scope, year], true);
resetOnNotFound(review.error);

const showYear = (y: number) =>
  router.push({ query: { scope: scope.value, ...periodQuery(periodFor("year", `${y}-01-01`)) } });

const today = useToday();
// Left and right move a year; "t" goes to the current year.
useStepShortcuts(
  (n) => showYear(year.value + n),
  () => showYear(Number(today.value.slice(0, 4))),
);

const overviewLink = (p: Period): RouteLocationRaw => ({ path: "/", query: { scope: scope.value, ...periodQuery(p) } });
const productLink = (webshopId: number): RouteLocationRaw => ({
  path: `/products/${webshopId}`,
  query: { scope: scope.value },
});
const receiptsLink = computed<RouteLocationRaw>(() => ({
  path: "/receipts",
  query: { scope: scope.value, ...periodQuery(yearPeriod.value), excluded: "counted" },
}));

const max = (xs: number[]) => Math.max(0, ...xs);

/** The loaded review, if it is for the year and scope shown. */
const current = computed(() => {
  const r = review.data.value;
  return r && r.year === year.value ? r : null;
});

interface Tile {
  label: string;
  value: string;
  change?: { text: string; dir: ChangeDirection };
  /** The year before, for comparison. */
  sub?: string;
  to?: RouteLocationRaw;
}

const tiles = computed<Tile[]>(() => {
  const r = current.value;
  if (!r) return [];
  const prev = r.previous;
  /** A tile compared with the year before, when there is one. */
  const compared = (label: string, now: number | null, before: number | null, shown: (n: number) => string): Tile => ({
    label,
    value: now === null ? "—" : shown(now),
    change: prev && now !== null && before ? formatChange((now - before) / before) : undefined,
    sub: prev && before !== null ? t("year.vsPrevious", { amount: shown(before), year: r.year - 1 }) : undefined,
  });
  return [
    compared(t("year.total"), r.total_cents, prev?.total_cents ?? null, formatEuro),
    { ...compared(t("year.receipts"), r.receipt_count, prev?.receipt_count ?? null, String), to: receiptsLink.value },
    compared(t("year.average"), r.average_receipt_cents, prev?.average_receipt_cents ?? null, formatEuro),
    { ...compared(t("year.bonus"), r.bonus_cents, prev?.bonus_cents ?? null, formatEuro), change: undefined },
    { label: t("year.stamps"), value: formatEuro(r.stamps_cents) },
    { label: t("year.depositPaid"), value: formatEuro(r.deposit_paid_cents) },
    {
      label: t("year.depositReturned"),
      value: r.deposit_returned_cents === null ? "—" : formatEuro(r.deposit_returned_cents),
    },
  ];
});

const months = computed(() => {
  const r = current.value;
  if (!r) return [];
  const top = max(r.months);
  return yearMonths(`${r.year}-01-01`).map((p, i) => ({
    key: p.start,
    label: formatMonth(p.start),
    value: formatEuro(r.months[i]),
    share: top > 0 ? Math.max(0, r.months[i]) / top : 0,
    to: overviewLink(p),
  }));
});

const productRow = (p: YearProduct, value: string, share: number) => ({
  key: `${p.webshop_id ?? "h"}:${p.hq_id}`,
  label: p.title,
  sublabel: t("year.times", { n: p.times_bought }, p.times_bought),
  value,
  share,
  to: p.webshop_id !== null ? productLink(p.webshop_id) : undefined,
});

const bySpend = computed(() => {
  const list = current.value?.top_by_spend ?? [];
  const top = max(list.map((p) => p.spent_cents));
  return list.map((p) => productRow(p, formatEuro(p.spent_cents), top > 0 ? Math.max(0, p.spent_cents) / top : 0));
});
const byCount = computed(() => {
  const list = current.value?.top_by_count ?? [];
  const top = max(list.map((p) => p.times_bought));
  return list.map((p) =>
    productRow(p, t("year.times", { n: p.times_bought }, p.times_bought), top > 0 ? p.times_bought / top : 0),
  );
});

const categories = computed(() => {
  const r = current.value;
  if (!r) return [];
  const shares = listShares(r.categories.map((c) => c.cents));
  return r.categories.map((c, i) => ({
    key: c.group.key,
    label: bucketLabel({ kind: c.group.kind, label: c.group.name, rest: c.group.rest }, t),
    value: formatEuro(c.cents),
    share: shares[i],
    color: c.group.color ? groupColor(c.group.color) : undefined,
    to: {
      path: "/products",
      query: { scope: scope.value, group: c.group.key, from: yearPeriod.value.start, to: yearPeriod.value.end },
    },
  }));
});

/** The categories without a bar (negative amounts), as money; null when there are none. */
const unbarred = computed(() => {
  const cents = unbarredCents((current.value?.categories ?? []).map((c) => c.cents));
  return cents === 0 ? null : formatEuro(cents);
});

const rises = computed(() =>
  (current.value?.price_rises ?? []).map((p) => ({
    key: p.webshop_id,
    label: p.title,
    sublabel: `${formatDayMonth(p.first_bought)} – ${formatDayMonth(p.last_bought)}`,
    value: `${unitPrice(p.before_cents, p.unit, t)} → ${unitPrice(p.now_cents, p.unit, t)}`,
    change: formatChange(p.change),
    to: productLink(p.webshop_id),
  })),
);

/** The short name of a weekday, Monday first; 1 January 2024 was a Monday. */
const weekdayName = (i: number) => formatWeekday(`2024-01-0${i + 1}`);

const habits = computed(() => {
  const r = current.value;
  if (!r || r.receipt_count === 0) return null;
  const day = r.weekdays.indexOf(max(r.weekdays));
  const hour = r.hours.indexOf(max(r.hours));
  const top = max(r.weekdays);
  const pad = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;
  return {
    day: t("year.busiestDay", { day: weekdayName(day) }),
    hour: t("year.busiestHour", { from: pad(hour), to: pad(hour + 1) }),
    rows: r.weekdays.map((n, i) => ({ key: i, label: weekdayName(i), value: String(n), share: top > 0 ? n / top : 0 })),
  };
});
</script>

<template>
  <div class="flex flex-col gap-[20px]">
    <div class="flex flex-wrap items-center gap-sm">
      <h1 class="text-[22px] font-bold">{{ t("year.title", { year }) }}</h1>
      <div class="ml-auto flex items-center gap-sm">
        <AppButton :aria-label="t('year.previous')" data-test="year-previous" @click="showYear(year - 1)">‹</AppButton>
        <AppButton :aria-label="t('year.next')" data-test="year-next" @click="showYear(year + 1)">›</AppButton>
      </div>
    </div>
    <div class="flex flex-wrap items-center gap-md">
      <ScopeSwitcher />
      <RouterLink :to="overviewLink(yearPeriod)" class="text-[13px] font-semibold text-accent hover:underline">
        {{ t("year.back") }}
      </RouterLink>
    </div>

    <Banner v-if="review.error.value" tone="warning">{{ t("year.loadError") }}</Banner>
    <p v-else-if="!current" role="status" class="text-muted">{{ t("year.loading") }}</p>
    <p v-else-if="current.receipt_count === 0" data-test="year-empty" class="card px-lg py-xl text-center text-muted">
      {{ t("year.empty", { year }) }}
    </p>

    <template v-if="current && current.receipt_count > 0">
      <section class="card grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4">
        <template v-for="tile in tiles" :key="tile.label">
          <RouterLink v-if="tile.to" :to="tile.to" class="min-w-0 hover:bg-surface [&:hover_.caps]:text-accent">
            <StatTile data-test="year-stat" :label="tile.label" :value="tile.value" :change="tile.change" :sub="tile.sub" />
          </RouterLink>
          <StatTile v-else data-test="year-stat" :label="tile.label" :value="tile.value" :change="tile.change" :sub="tile.sub" />
        </template>
      </section>

      <SpendHeatmap :scope="scope" :from="yearPeriod.start" :to="yearPeriod.end" :year="year" :title="t('heatmap.title')" />

      <div class="grid items-start gap-[20px] md:grid-cols-2">
        <Panel data-test="year-months" :title="t('year.months')">
          <ColumnLabels :left="t('columns.month')" :right="t('columns.spent')" />
          <ListRow v-for="m in months" :key="m.key" :label="m.label" :value="m.value" :share="m.share" :to="m.to" />
        </Panel>

        <Panel data-test="year-categories" :title="t('year.categories')">
          <ColumnLabels :left="t('columns.category')" :right="t('columns.spent')" />
          <ListRow
            v-for="c in categories"
            :key="c.key"
            :label="c.label"
            :value="c.value"
            :share="c.share"
            :color="c.color"
            :to="c.to"
          />
          <p v-if="unbarred" data-test="year-unbarred" class="mt-sm text-[13px] text-muted">
            {{ t("overview.notInBars", { amount: unbarred }) }}
          </p>
        </Panel>

        <Panel data-test="year-top-spend" :title="t('year.topSpend')">
          <ColumnLabels :left="t('columns.product')" :right="t('columns.spent')" />
          <ListRow
            v-for="p in bySpend"
            :key="p.key"
            :label="p.label"
            :sublabel="p.sublabel"
            :value="p.value"
            :share="p.share"
            :to="p.to"
          />
        </Panel>
        <Panel data-test="year-top-count" :title="t('year.topCount')">
          <ColumnLabels :left="t('columns.product')" :right="t('columns.times')" />
          <ListRow v-for="p in byCount" :key="p.key" :label="p.label" :value="p.value" :share="p.share" :to="p.to" />
        </Panel>

        <Panel data-test="year-rises" :title="t('year.priceRises')">
          <p v-if="rises.length === 0" class="text-muted">{{ t("year.noRises") }}</p>
          <ListRow
            v-for="p in rises"
            :key="p.key"
            :label="p.label"
            :sublabel="p.sublabel"
            :value="p.value"
            :change="p.change"
            :to="p.to"
          />
        </Panel>

        <Panel v-if="habits" data-test="year-habits" :title="t('year.habits')">
          <p class="font-medium">{{ habits.day }}</p>
          <p class="text-[13px] text-muted">{{ habits.hour }}</p>
          <div class="mt-md">
            <ColumnLabels :left="t('columns.weekday')" :right="t('columns.receipts')" />
            <ListRow v-for="d in habits.rows" :key="d.key" :label="d.label" :value="d.value" :share="d.share" />
          </div>
        </Panel>
      </div>
    </template>
  </div>
</template>
