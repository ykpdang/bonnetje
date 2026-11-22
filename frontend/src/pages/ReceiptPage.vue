<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { getReceipt } from "../api/endpoints";
import type { ReceiptMarks } from "../api/types";
import Banner from "../components/Banner.vue";
import DataTable, { type Column } from "../components/DataTable.vue";
import ExportLink from "../components/ExportLink.vue";
import Panel from "../components/Panel.vue";
import ReceiptMarksPanel from "../components/ReceiptMarksPanel.vue";
import { useAsync } from "../composables/useAsync";
import { useMe } from "../composables/useMe";
import { periodQuery, useScope } from "../composables/useScope";
import { useToday } from "../composables/useToday";
import { formatDayTime, formatEuro, formatQuantity } from "../lib/format";

const { t } = useI18n();
const route = useRoute();
const { scope, period } = useScope();
const today = useToday();

const receiptId = computed(() => Number(route.params.id));
const receipt = useAsync(() => getReceipt(receiptId.value), [receiptId], true);
const { me } = useMe();
/** Only the receipt's owner changes its tags and whether it counts. */
const editable = computed(() => !!me.value && me.value.id === receipt.data.value?.user_id);

function applyMarks(marks: ReceiptMarks) {
  if (receipt.data.value) receipt.data.value = { ...receipt.data.value, ...marks };
}

const columns = computed<Column[]>(() => [
  { key: "text", label: t("receipt.receiptText") },
  { key: "product", label: t("receipt.product") },
  { key: "category", label: t("receipt.category") },
  { key: "quantity", label: t("receipt.quantity"), align: "right" },
  { key: "amount", label: t("receipt.amount"), align: "right" },
  { key: "discount", label: t("receipt.discount"), align: "right" },
  { key: "net", label: t("receipt.net"), align: "right" },
]);

const rows = computed(() =>
  (receipt.data.value?.lines ?? []).map((l) => ({
    text: l.name,
    product: l.title ?? "",
    webshopId: l.webshop_id,
    hqId: l.hq_id,
    categoryId: l.category_path.at(-1)?.id ?? null,
    unknown: l.group.kind === "unknown",
    category: l.group.kind === "unknown" ? t("category.unknown") : l.category_path.map((c) => c.name).join(" › "),
    quantity: formatQuantity(l),
    amount: formatEuro(l.amount_cents),
    discount: l.discount_share_cents === 0 ? "" : formatEuro(l.discount_share_cents),
    net: formatEuro(l.net_cents),
  })),
);

const productLink = (webshopId: number) => ({
  path: `/products/${webshopId}`,
  query: { scope: scope.value },
});

/** A category's products, all time, in the scope. */
const categoryLink = (taxonomyId: number) => ({
  path: "/products",
  query: { scope: scope.value, taxonomy: String(taxonomyId) },
});

/** Back to the list this receipt was opened from: the same scope, period, sort and filters. */
const listLink = computed(() => ({
  path: "/receipts",
  query: { ...route.query, scope: scope.value, ...periodQuery(period.value) },
}));

/**
 * The rows above the total. Together they add up to the receipt total: the
 * adjustment is whatever the lines, deposit and stamps leave over.
 */
const totals = computed(() => {
  const r = receipt.data.value;
  if (!r) return [];
  const net = r.lines.reduce((s, l) => s + l.net_cents, 0);
  const deposit = r.lines.reduce((s, l) => s + l.deposit_cents, 0);
  const adjustment = r.total_cents - net - deposit - r.stamps_cents;
  const out = [{ key: "net", label: t("receipt.itemsNet"), cents: net }];
  if (deposit !== 0) out.push({ key: "deposit", label: t("category.deposit"), cents: deposit });
  if (r.stamps_cents !== 0) out.push({ key: "stamps", label: t("category.stamps"), cents: r.stamps_cents });
  if (adjustment !== 0) out.push({ key: "adjustment", label: t("category.adjustment"), cents: adjustment });
  return out;
});
</script>

<template>
  <div class="flex flex-col gap-lg">
    <RouterLink :to="listLink" class="self-start text-[13px] font-semibold text-accent hover:underline">{{ t("receipt.back") }}</RouterLink>

    <Banner v-if="receipt.error.value" tone="warning">{{ t("receipt.loadError") }}</Banner>

    <template v-else-if="receipt.data.value">
      <div class="min-w-0">
        <h1 class="text-[22px] font-bold">{{ receipt.data.value.store ?? t("routes.receipt") }}</h1>
        <p data-test="receipt-time" class="text-muted">{{ formatDayTime(receipt.data.value.purchased_at, today) }}</p>
      </div>

      <Banner v-if="receipt.data.value.excluded" data-test="excluded-banner" tone="info">
        {{ t("receipt.excludedBanner") }}
      </Banner>

      <ReceiptMarksPanel
        :receipt-id="receipt.data.value.id"
        :tags="receipt.data.value.tags"
        :excluded="receipt.data.value.excluded"
        :editable="editable"
        @changed="applyMarks"
      />

      <Panel :title="t('receipt.lines')">
        <DataTable :columns="columns" :rows="rows">
          <template #cell-product="{ row }">
            <RouterLink
              v-if="row.webshopId !== null"
              data-test="line-product"
              :to="productLink(row.webshopId as number)"
              class="font-medium text-accent hover:underline"
            >
              {{ row.product }}
            </RouterLink>
          </template>
          <template #cell-category="{ row }">
            <RouterLink
              v-if="row.unknown && row.hqId !== null"
              data-test="line-fix"
              :to="{ path: '/categories', query: { fix: String(row.hqId) } }"
              class="font-medium text-accent hover:underline"
            >
              {{ row.category }}
            </RouterLink>
            <RouterLink
              v-else-if="row.categoryId !== null"
              data-test="line-category"
              :to="categoryLink(row.categoryId as number)"
              class="hover:text-accent hover:underline"
            >
              {{ row.category }}
            </RouterLink>
            <template v-else>{{ row.category }}</template>
          </template>
        </DataTable>
      </Panel>

      <Panel v-if="receipt.data.value.discounts.length > 0" data-test="discounts" :title="t('receipt.discounts')">
        <div
          v-for="(d, i) in receipt.data.value.discounts"
          :key="i"
          class="flex items-center justify-between gap-sm border-b border-line py-sm last:border-b-0"
        >
          <span class="min-w-0 truncate" :title="d.name">{{ d.name }}</span>
          <span class="shrink-0 font-semibold tabular-nums text-down">{{ formatEuro(d.amount_cents) }}</span>
        </div>
      </Panel>

      <Panel data-test="totals" :title="t('receipt.totals')">
        <div
          v-for="row in totals"
          :key="row.key"
          class="flex items-center justify-between gap-sm border-b border-line py-sm text-muted"
        >
          <span>{{ row.label }}</span>
          <span class="font-semibold tabular-nums text-fg">{{ formatEuro(row.cents) }}</span>
        </div>
        <div class="flex items-center justify-between gap-sm pt-sm text-[17px] font-bold">
          <span>{{ t("receipt.total") }}</span>
          <span class="tabular-nums">{{ formatEuro(receipt.data.value.total_cents) }}</span>
        </div>
      </Panel>

      <ExportLink :scope="scope" :from="period.start" :to="period.end" />
    </template>
  </div>
</template>
