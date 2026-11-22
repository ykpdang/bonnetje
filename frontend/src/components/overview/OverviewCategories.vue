<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import type { Line } from "../../api/types";
import { useOverviewData } from "../../composables/useOverviewData";
import { useScope } from "../../composables/useScope";
import { bucketChange, bucketLabel, drillBuckets, listShares, topBuckets, unbarredCents, type Bucket } from "../../lib/aggregate";
import { formatChange, formatEuro, type ChangeDirection } from "../../lib/format";
import ColumnLabels from "../ColumnLabels.vue";
import ListRow from "../ListRow.vue";
import Panel from "../Panel.vue";

/** The period's spending per category, with a drill-down into subcategories and products. */
const { t } = useI18n();
const { scope } = useScope();
const { view, colorOf } = useOverviewData();

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/** One step of the drill-down: the bucket that was opened. */
interface Crumb {
  key: string;
  label: string;
  color: string;
}

const drill = ref<Crumb[]>([]);

interface Row {
  key: string;
  label: string;
  /** For products: how often it was bought. */
  sublabel?: string;
  value: string;
  cents: number;
  /** Part of the positive rows listed; undefined for a row without a bar. */
  share: number | undefined;
  color: string;
  change: { text: string; dir: ChangeDirection };
  crumb?: Crumb;
  to?: RouteLocationRaw;
  fix: boolean;
}

const productLink = (webshopId: number): RouteLocationRaw => ({
  path: `/products/${webshopId}`,
  query: { scope: scope.value },
});

/** The Products tab for the opened level of the drill-down: its group, and its deepest category. */
const drillProducts = computed(() => {
  const v = view.value;
  const [top, ...cats] = drill.value;
  if (!v || !top) return null;
  const last = cats.at(-1);
  const filter = last ? { group: top.key, taxonomy: last.key.slice("cat:".length) } : { group: top.key };
  return {
    to: { path: "/products", query: { scope: scope.value, ...filter, from: v.period.start, to: v.period.end } },
    label: t("overview.productsIn", { name: (last ?? top).label }),
  };
});

const list = computed(() => {
  const v = view.value;
  if (!v) return null;
  const [top, ...cats] = drill.value;

  let buckets: Bucket[];
  let changeOf: (b: Bucket) => number | null;
  if (!top) {
    buckets = topBuckets(v.currentLines, v.currentReceipts);
    changeOf = (b) => bucketChange(v.currentLines, v.previousLines, b.key);
  } else {
    // Keep the lines of the opened bucket and categories.
    const narrow = (lines: Line[]) =>
      lines.filter((l) => l.group.key === top.key && cats.every((c, i) => `cat:${l.drill_path[i]?.id}` === c.key));
    buckets = drillBuckets(narrow(v.currentLines), cats.length);
    const before = new Map(drillBuckets(narrow(v.previousLines), cats.length).map((b) => [b.key, b.cents]));
    changeOf = (b) => {
      const base = before.get(b.key) ?? 0;
      return base === 0 ? null : (b.cents - base) / base;
    };
  }

  const total = top ? sum(buckets.map((b) => b.cents)) : v.total;
  const shares = listShares(buckets.map((b) => b.cents));
  const rows = buckets.map<Row>((b, i) => {
    const label = bucketLabel(b, t);
    const color = top ? top.color : colorOf.value(b.key);
    const drillable = ["group", "ah", "unknown", "category"].includes(b.kind);
    const purchases = new Set(b.lines.map((l) => l.receipt_id)).size;
    return {
      key: b.key,
      label,
      sublabel: b.kind === "product" ? t("overview.purchases", { n: purchases }, purchases) : undefined,
      value: formatEuro(b.cents),
      cents: b.cents,
      share: shares[i],
      color,
      change: formatChange(changeOf(b)),
      crumb: drillable ? { key: b.key, label, color } : undefined,
      to: b.kind === "product" && b.webshopId !== undefined ? productLink(b.webshopId) : undefined,
      fix: b.kind === "unknown",
    };
  });
  const unbarred = unbarredCents(buckets.map((b) => b.cents));
  return { total, rows, unbarred: unbarred === 0 ? null : formatEuro(unbarred) };
});

function openCrumb(crumb: Crumb) {
  drill.value = [...drill.value, crumb];
}

/** Go back to the level after `depth` crumbs; 0 is all categories. */
function backTo(depth: number) {
  drill.value = drill.value.slice(0, depth);
}
</script>

<template>
  <Panel v-if="list" data-test="categories" :title="t('overview.categories')">
    <nav v-if="drill.length" data-test="breadcrumb" class="mb-sm flex flex-wrap items-center gap-xs text-[13px]">
      <button type="button" class="font-medium text-accent hover:underline" @click="backTo(0)">
        {{ t("overview.allCategories") }}
      </button>
      <template v-for="(c, i) in drill" :key="c.key">
        <span class="text-muted" aria-hidden="true">›</span>
        <button v-if="i < drill.length - 1" type="button" class="font-medium text-accent hover:underline" @click="backTo(i + 1)">
          {{ c.label }}
        </button>
        <span v-else aria-current="page" class="font-semibold">{{ c.label }}</span>
      </template>
      <span class="ml-auto font-semibold tabular-nums">{{ formatEuro(list.total) }}</span>
    </nav>
    <RouterLink
      v-if="drillProducts"
      data-test="drill-products"
      :to="drillProducts.to"
      class="mb-sm inline-block text-[13px] font-semibold text-accent hover:underline"
    >
      {{ drillProducts.label }}
    </RouterLink>

    <p v-if="list.rows.length === 0" class="text-muted">{{ t("overview.noSpending") }}</p>
    <template v-else>
      <ColumnLabels :left="drill.length ? drill[drill.length - 1].label : t('columns.category')" :right="t('columns.spent')" />
      <div v-for="row in list.rows" :key="row.key" data-test="bucket" class="flex items-center gap-sm">
        <ListRow
          class="min-w-0 flex-1"
          :label="row.label"
          :sublabel="row.sublabel"
          :value="row.value"
          :change="row.change"
          :share="row.share"
          :color="row.color"
          :to="row.to"
          :button="!!row.crumb"
          @select="row.crumb && openCrumb(row.crumb)"
        />
        <RouterLink v-if="row.fix" to="/categories" class="shrink-0 text-[13px] font-semibold text-accent hover:underline">
          {{ t("overview.fix") }}
        </RouterLink>
      </div>
      <p v-if="list.unbarred" data-test="unbarred" class="mt-sm text-[13px] text-muted">
        {{ t("overview.notInBars", { amount: list.unbarred }) }}
      </p>
    </template>
  </Panel>
</template>
