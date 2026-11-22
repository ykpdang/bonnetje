<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { useOverviewData } from "../../composables/useOverviewData";
import { useScope } from "../../composables/useScope";
import { formatEuro } from "../../lib/format";
import ColumnLabels from "../ColumnLabels.vue";
import ListRow from "../ListRow.vue";
import Panel from "../Panel.vue";

/** The products bought most in the period, by spend or by the number of receipts they are on. */
const { t } = useI18n();
const { scope, period } = useScope();
const { view } = useOverviewData();

const TOP_PRODUCTS = 8;
const productOrder = ref<"spend" | "count">("spend");

const topProducts = computed(() => {
  const v = view.value;
  if (!v) return [];
  const byKey = new Map<string, { label: string; webshopId: number | null; cents: number; receipts: Set<number> }>();
  for (const l of v.currentLines) {
    const key = l.webshop_id !== null ? `product:${l.webshop_id}` : `name:${l.name}`;
    const entry = byKey.get(key) ?? { label: l.title ?? l.name, webshopId: l.webshop_id, cents: 0, receipts: new Set() };
    entry.cents += l.net_cents;
    entry.receipts.add(l.receipt_id);
    byKey.set(key, entry);
  }
  const bySpend = productOrder.value === "spend";
  const measure = (e: { cents: number; receipts: Set<number> }) => (bySpend ? e.cents : e.receipts.size);
  const list = [...byKey.entries()]
    .filter(([, e]) => measure(e) > 0)
    .sort(([ka, a], [kb, b]) => measure(b) - measure(a) || b.cents - a.cents || ka.localeCompare(kb))
    .slice(0, TOP_PRODUCTS);
  const top = list.length ? measure(list[0][1]) : 0;
  return list.map(([key, e]) => ({
    key,
    label: e.label,
    value: bySpend ? formatEuro(e.cents) : t("overview.purchases", { n: e.receipts.size }, e.receipts.size),
    share: top > 0 ? measure(e) / top : 0,
    to: e.webshopId !== null ? { path: `/products/${e.webshopId}`, query: { scope: scope.value } } : undefined,
  }));
});

/** All products bought in the shown period, on the Products tab. */
const periodProducts = computed<RouteLocationRaw>(() => ({
  path: "/products",
  query: { scope: scope.value, from: period.value.start, to: period.value.end },
}));
</script>

<template>
  <Panel
    v-if="view"
    data-test="top-products"
    :title="t('overview.topProducts')"
    :more-to="periodProducts"
    :more-label="t('overview.periodProducts')"
  >
    <template #actions>
      <div role="group" :aria-label="t('overview.topProductsOrder')" class="flex gap-md">
        <button
          type="button"
          class="tab-switch"
          data-test="top-by-spend"
          :aria-pressed="productOrder === 'spend'"
          @click="productOrder = 'spend'"
        >
          {{ t("overview.bySpend") }}
        </button>
        <button
          type="button"
          class="tab-switch"
          data-test="top-by-count"
          :aria-pressed="productOrder === 'count'"
          @click="productOrder = 'count'"
        >
          {{ t("overview.byCount") }}
        </button>
      </div>
    </template>
    <p v-if="topProducts.length === 0" class="text-muted">{{ t("overview.noSpending") }}</p>
    <template v-else>
      <ColumnLabels :left="t('columns.product')" :right="productOrder === 'spend' ? t('columns.spent') : t('columns.times')" />
      <ListRow
        v-for="p in topProducts"
        :key="p.key"
        data-test="top-product"
        :label="p.label"
        :value="p.value"
        :share="p.share"
        :to="p.to"
      />
    </template>
  </Panel>
</template>
