<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getSavings } from "../api/endpoints";
import type { DiscountKind, SavingsProduct } from "../api/types";
import Banner from "../components/Banner.vue";
import ColumnLabels from "../components/ColumnLabels.vue";
import ListRow from "../components/ListRow.vue";
import Panel from "../components/Panel.vue";
import PeriodPicker from "../components/PeriodPicker.vue";
import ProductTabs from "../components/ProductTabs.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import StapleOffersPanel from "../components/savings/StapleOffersPanel.vue";
import { useAsync } from "../composables/useAsync";
import { useScope } from "../composables/useScope";
import { formatEuro, formatPeriod, formatRange } from "../lib/format";
import { savedShare } from "../lib/savings";

/**
 * What discounts saved in the picked period, by kind against the same days a
 * year earlier, the products that saved most, and the current offers on the
 * products bought regularly.
 */
const { t } = useI18n();
const { scope, period, periodKey, resetOnNotFound } = useScope();

const savings = useAsync(() => getSavings(scope.value, period.value.start, period.value.end), [scope, periodKey], "finished");
resetOnNotFound(savings.error);

const shown = computed(() => {
  const s = savings.data.value;
  if (!s) return null;
  const before = new Map<DiscountKind, number>(s.previous_year.kinds.map((k) => [k.kind, k.saved_cents]));
  const pct = savedShare(s);
  return {
    total: formatEuro(s.saved_cents),
    share: pct !== null ? t("bonus.saved.ofSpent", { pct }) : null,
    lastYear: formatRange(s.previous_year.period_from, s.previous_year.period_to),
    lastYearTotal: formatEuro(s.previous_year.saved_cents),
    kinds: s.kinds.map((k) => ({
      kind: k.kind,
      label: t(`bonus.kinds.${k.kind}`),
      help: t(`bonus.kindHelp.${k.kind}`),
      count: t("bonus.count", { n: k.count }, k.count),
      value: formatEuro(k.saved_cents),
      before: formatEuro(before.get(k.kind) ?? 0),
    })),
    products: s.products,
    topSaving: s.products[0]?.saved_cents ?? 0,
  };
});

const productLink = (p: SavingsProduct): RouteLocationRaw | undefined =>
  p.webshop_id !== null ? { path: `/products/${p.webshop_id}`, query: { scope: scope.value } } : undefined;
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.bonus") }}</h1>
    <ProductTabs />
    <div class="flex flex-wrap items-center gap-md">
      <ScopeSwitcher />
      <PeriodPicker class="md:ml-auto" />
    </div>

    <Panel data-test="savings-detail" :title="t('bonus.detailTitle')">
      <p class="mb-md text-muted">{{ t("bonus.intro") }}</p>
      <Banner v-if="savings.error.value" tone="warning">{{ t("bonus.saved.loadError") }}</Banner>
      <div v-else-if="shown" class="flex flex-col gap-lg" :class="{ 'opacity-50': savings.loading.value }">
        <div>
          <p data-test="detail-total" class="text-[28px] font-bold tabular-nums">{{ shown.total }}</p>
          <p class="text-[13px] text-muted">
            {{ formatPeriod(period) }}<template v-if="shown.share"> · {{ shown.share }}</template>
          </p>
        </div>

        <table class="w-full text-left" data-test="detail-kinds" :aria-label="t('bonus.detailTitle')">
          <thead>
            <tr class="caps text-muted">
              <th scope="col" class="pb-[6px] font-normal">{{ t("bonus.columns.kind") }}</th>
              <th scope="col" class="pb-[6px] text-right font-normal">{{ t("bonus.columns.saved") }}</th>
              <th scope="col" class="pb-[6px] pl-md text-right font-normal">
                {{ t("bonus.columns.lastYear") }}
                <span class="block text-[11px] normal-case tracking-normal" data-test="last-year-range">{{ shown.lastYear }}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="k in shown.kinds" :key="k.kind" data-test="detail-kind" class="border-t border-line align-top">
              <th scope="row" class="py-sm pr-md font-normal">
                <span class="block font-medium">{{ k.label }}</span>
                <span class="block text-[13px] text-muted">{{ k.count }} · {{ k.help }}</span>
              </th>
              <td class="py-sm text-right font-semibold tabular-nums">{{ k.value }}</td>
              <td class="py-sm pl-md text-right tabular-nums text-muted">{{ k.before }}</td>
            </tr>
          </tbody>
          <tfoot>
            <tr class="border-t-2 border-line">
              <th scope="row" class="py-sm font-semibold">{{ t("bonus.saved.title") }}</th>
              <td class="py-sm text-right font-bold tabular-nums">{{ shown.total }}</td>
              <td data-test="detail-last-year" class="py-sm pl-md text-right font-semibold tabular-nums text-muted">
                {{ shown.lastYearTotal }}
              </td>
            </tr>
          </tfoot>
        </table>

        <section>
          <h3 class="text-[15px] font-bold">{{ t("bonus.topProducts") }}</h3>
          <p class="mb-sm text-[13px] text-muted">{{ t("bonus.topProductsHelp") }}</p>
          <p v-if="shown.products.length === 0" data-test="detail-no-products" class="text-muted">{{ t("bonus.noProducts") }}</p>
          <template v-else>
            <ColumnLabels :left="t('columns.product')" :right="t('bonus.columns.saved')" />
            <ListRow
              v-for="p in shown.products"
              :key="`${p.webshop_id}-${p.hq_id}`"
              data-test="detail-product"
              :label="p.title"
              :sublabel="t('bonus.times', { n: p.times }, p.times)"
              :value="formatEuro(p.saved_cents)"
              :share="shown.topSaving > 0 ? p.saved_cents / shown.topSaving : 0"
              :to="productLink(p)"
            />
          </template>
        </section>
      </div>
    </Panel>

    <div id="offers">
      <StapleOffersPanel :scope="scope" />
    </div>
  </div>
</template>
