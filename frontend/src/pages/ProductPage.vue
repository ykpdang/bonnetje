<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import type { EChartsOption } from "echarts";
import { getProduct } from "../api/endpoints";
import type { Purchase } from "../api/types";
import Banner from "../components/Banner.vue";
import DataTable, { type Column } from "../components/DataTable.vue";
import EChart from "../components/EChart.vue";
import EmptyState from "../components/EmptyState.vue";
import EstimatedBadge from "../components/EstimatedBadge.vue";
import Panel from "../components/Panel.vue";
import TagChip from "../components/TagChip.vue";
import ProductFactsPanel from "../components/ProductFactsPanel.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import { useAsync } from "../composables/useAsync";
import { useScope } from "../composables/useScope";
import { useToday } from "../composables/useToday";
import { formatDay, formatDayTime, formatInstantDayMonth, formatEuro, formatQuantity, salesUnitLabel } from "../lib/format";
import { htmlLines } from "../lib/html";
import { storeAddress } from "../lib/stores";

const { t } = useI18n();
const route = useRoute();
const { scope } = useScope();
const today = useToday();

const webshopId = computed(() => Number(route.params.webshopId));

const detail = useAsync(() => getProduct(webshopId.value, scope.value), [webshopId, scope], true);

const purchases = computed(() => detail.data.value?.purchases ?? []);

// ---- prices ----

/**
 * What the chart compares: the shelf price per kg or litre ("unit"), or per
 * sales unit ("size"): per item, or for a weighed product per its own sales
 * unit, such as 500 g.
 */
type Basis = "unit" | "size";

const chosenBasis = ref<Basis>("unit");

/** The unit of the newest purchase priced per kg or litre. */
const priceUnit = computed(() => [...purchases.value].reverse().find((p) => p.price_unit !== null)?.price_unit ?? null);

const hasSizePrice = computed(() => purchases.value.some((p) => p.price_per_size_cents !== null));

/** The basis in use: both are offered only when both have prices. */
const basis = computed<Basis>(() => {
  if (priceUnit.value === null) return "size";
  if (!hasSizePrice.value) return "unit";
  return chosenBasis.value;
});

const canSwitch = computed(() => priceUnit.value !== null && hasSizePrice.value);

/** The newest purchase with a price per sales unit; its unit labels that basis. */
const sizeReference = computed(() => [...purchases.value].reverse().find((p) => p.price_per_size_cents !== null) ?? null);

/** The sales unit the "size" basis is labelled with, for example "500 g". */
const sizeName = computed(() => salesUnitLabel(sizeReference.value?.sales_unit_size ?? null));

/** Whether the "size" basis is per weighed sales unit rather than per item. */
const sizeWeighed = computed(() => sizeReference.value?.weight_amount != null);

/**
 * The shelf price on a basis, in cents. A purchase priced in another unit than
 * the basis is labelled with has none: on the "size" basis, a weighed purchase
 * with another sales unit, or a counted purchase under a weighed label, and the
 * other way round.
 */
function shelf(p: Purchase, on: Basis = basis.value): number | null {
  if (on === "unit") return p.price_unit === priceUnit.value ? p.price_per_unit_cents : null;
  const weighedHere = p.weight_amount !== null;
  if (weighedHere !== sizeWeighed.value) return null;
  if (weighedHere && salesUnitLabel(p.sales_unit_size) !== sizeName.value) return null;
  return p.price_per_size_cents;
}

/** Purchases with a shelf price that the chart leaves out, because it is for another unit. */
const hiddenCount = computed(
  () => purchases.value.filter((p) => p.shelf_price_cents !== null && shelf(p) === null).length,
);

/** What was paid after bonus, on the same basis as a shelf price. */
function paid(p: Purchase, shelfCents: number | null): number | null {
  if (shelfCents === null || p.amount_cents === 0) return null;
  return Math.round((shelfCents * p.net_cents) / p.amount_cents);
}

function perUnitText(cents: number, unit: "kg" | "l"): string {
  return t(`finding.per.${unit}`, { amount: formatEuro(cents) });
}

function perSizeText(p: Purchase, cents: number): string {
  if (p.weight_amount === null) return formatEuro(cents);
  return t("product.perSize", { amount: formatEuro(cents), size: salesUnitLabel(p.sales_unit_size) });
}

/** The shelf price per sales unit, with the price per kg or litre after it. */
function shelfText(p: Purchase): string {
  const parts: string[] = [];
  if (p.price_per_size_cents !== null) parts.push(perSizeText(p, p.price_per_size_cents));
  if (p.price_per_unit_cents !== null && p.price_unit !== null) {
    parts.push(perUnitText(p.price_per_unit_cents, p.price_unit));
  }
  return parts.length ? parts.join(" · ") : "—";
}

/** Paid after bonus per sales unit (or per kg), with the line total when it differs. */
function paidText(p: Purchase): string {
  let each: string;
  const perSize = paid(p, p.price_per_size_cents);
  const perUnit = paid(p, p.price_per_unit_cents);
  if (perSize !== null) {
    each = perSizeText(p, perSize);
    if (p.weight_amount !== null && perUnit !== null && p.price_unit !== null) each += ` · ${perUnitText(perUnit, p.price_unit)}`;
  } else if (p.weight_amount !== null && perUnit !== null && p.price_unit !== null) each = perUnitText(perUnit, p.price_unit);
  else each = formatEuro(p.net_cents);
  const whole = p.weight_amount !== null || p.quantity !== 1;
  return whole ? `${each} ${t("product.lineTotal", { amount: formatEuro(p.net_cents) })}` : each;
}

const axisName = computed(() => {
  if (basis.value === "unit" && priceUnit.value !== null) return t(`product.axis.${priceUnit.value}`);
  return sizeWeighed.value ? t("product.axis.size", { size: sizeName.value }) : t("product.axis.item");
});

const basisLabel = computed(() =>
  sizeWeighed.value ? t("product.basis.size", { size: sizeName.value }) : t("product.basis.item"),
);

// ---- chart ----

const PRICE_COLOR = "var(--color-accent)";
const PAID_COLOR = "var(--color-muted)";
const BONUS_COLOR = "var(--color-down)";

/** Purchase indexes where the pack size differs from the last purchase before it with a size. */
const sizeChanges = computed(() => {
  const changes: { index: number; size: string }[] = [];
  let last: string | null = null;
  purchases.value.forEach((p, index) => {
    if (p.sales_unit_size === null) return;
    if (last !== null && p.sales_unit_size !== last) changes.push({ index, size: p.sales_unit_size });
    last = p.sales_unit_size;
  });
  return changes;
});

const chart = computed<EChartsOption | null>(() => {
  const list = purchases.value;
  if (list.length === 0) return null;
  const toEuro = (cents: number | null) => (cents === null ? null : cents / 100);
  const shelfName = t("product.shelfPrice");
  const paidName = t("product.paidAfterBonus");
  const bonusName = t("product.bonus");
  return {
    tooltip: {
      trigger: "axis",
      // ECharts puts this string into innerHTML, so every line is escaped.
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const p = list[first.dataIndex];
        return htmlLines([
          formatDay(p.purchased_at),
          ...(p.sales_unit_size ? [`${t("product.size")}: ${p.sales_unit_size}`] : []),
          `${shelfName}: ${shelfText(p)}`,
          `${paidName}: ${paidText(p)}`,
          ...(p.excluded ? [t("product.excluded")] : []),
        ]);
      },
    },
    legend: { bottom: 0, data: [shelfName, paidName, bonusName] },
    grid: { left: 64, right: 16, top: 32, bottom: 40 },
    xAxis: { type: "category", data: list.map((p) => formatDay(p.purchased_at)) },
    yAxis: {
      type: "value",
      name: axisName.value,
      scale: true,
      axisLabel: { formatter: (value: number) => formatEuro(Math.round(value * 100)) },
    },
    series: [
      {
        type: "line",
        name: shelfName,
        symbol: "circle",
        symbolSize: 6,
        showAllSymbol: true,
        connectNulls: true,
        itemStyle: { color: PRICE_COLOR },
        lineStyle: { color: PRICE_COLOR },
        data: list.map((p) => toEuro(shelf(p))),
        markLine: {
          symbol: "none",
          lineStyle: { color: PAID_COLOR, type: "dashed" },
          data: sizeChanges.value.map((c) => ({ xAxis: c.index, label: { formatter: c.size } })),
        },
      },
      {
        type: "line",
        name: paidName,
        symbol: "emptyCircle",
        symbolSize: 6,
        showAllSymbol: true,
        connectNulls: true,
        itemStyle: { color: PAID_COLOR },
        lineStyle: { color: PAID_COLOR, type: "dashed" },
        data: list.map((p) => toEuro(paid(p, shelf(p)))),
      },
      {
        // A scatter series draws every marker; a line series hides some on a busy axis.
        type: "scatter",
        name: bonusName,
        symbol: "diamond",
        symbolSize: 14,
        itemStyle: { color: BONUS_COLOR },
        data: list.map((p) => (p.bonus ? toEuro(shelf(p)) : null)),
      },
    ],
  };
});

// ---- table ----

const columns = computed<Column[]>(() => [
  { key: "date", label: t("product.date") },
  { key: "quantity", label: t("product.quantity"), align: "right" },
  { key: "size", label: t("product.size") },
  { key: "shelf", label: t("product.shelfPrice"), align: "right" },
  { key: "paid", label: t("product.paidAfterBonus"), align: "right" },
  { key: "bonus", label: t("product.bonusColumn") },
]);

/** Newest purchase first; the API returns the oldest first. The date links to the receipt. */
const rows = computed(() =>
  [...purchases.value].reverse().map((p) => ({
    date: formatDayTime(p.purchased_at, today.value),
    receiptId: p.receipt_id,
    excluded: p.excluded,
    quantity: formatQuantity(p),
    size: p.sales_unit_size ?? "",
    shelf: shelfText(p),
    paid: paidText(p),
    bonus: p.bonus ? t("product.bonus") : "",
  })),
);

const categoryPath = computed(() =>
  (detail.data.value?.product.category_path ?? []).map((c) => c.name).join(" › "),
);

// ---- AH's facts and today's prices ----

const facts = computed(() => detail.data.value?.facts ?? null);

/** True when AH no longer sells the product; its last fetched price is not shown then. */
const delisted = computed(() => facts.value?.availability === "delisted");

/**
 * The regular shelf price of AH's latest fetch with its date, and the regular price per kg or
 * litre after it. Without a regular price, the fetched price stands in. The API leaves the
 * prices out when the fetch is older than the product refresh interval.
 */
const todayText = computed(() => {
  const today = detail.data.value?.today;
  if (!today || delisted.value) return null;
  const cents = today.was_cents ?? today.now_cents;
  if (cents === null) return null;
  const price = formatEuro(cents);
  const date = formatInstantDayMonth(today.fetched_at);
  if (today.unit_price_cents === null || today.unit_price_unit === null) {
    return t("productFacts.today", { date, price });
  }
  const unit = t(today.unit_price_unit === "kg" ? "productFacts.perKg" : "productFacts.perL", {
    amount: formatEuro(today.unit_price_cents),
  });
  return t("productFacts.todayUnit", { date, price, unit });
});

/** The lower price of an offer for everyone, when there is one. */
const todayOfferText = computed(() => {
  const today = detail.data.value?.today;
  if (!today || delisted.value || today.now_cents === null || today.was_cents === null) return null;
  if (today.now_cents >= today.was_cents) return null;
  const price = formatEuro(today.now_cents);
  return today.offer ? t("productFacts.todayOffer", { price, offer: today.offer }) : t("productFacts.todayOfferNoText", { price });
});

const personalText = computed(() => {
  const own = detail.data.value?.personal_offer;
  if (!own) return null;
  if (own.now_cents === null) {
    return own.description ? t("productFacts.personalOfferNoPrice", { offer: own.description }) : null;
  }
  const price = formatEuro(own.now_cents);
  return own.description
    ? t("productFacts.personalOfferText", { price, offer: own.description })
    : t("productFacts.personalOffer", { price });
});

const availabilityText = computed(() => {
  const f = facts.value;
  if (!f?.availability) return null;
  return f.availability === "other" ? f.availability_label : t(`productFacts.availability.${f.availability}`);
});

/** Whether the viewer's store carries the product; null when they chose none or it is not known. */
const store = computed(() => detail.data.value?.store ?? null);

const storeText = computed(() => {
  const s = store.value;
  if (!s) return "";
  return s.in_store ? t("store.inStore", { address: storeAddress(s.store) }) : t("store.notInStore");
});

const storeTitle = computed(() => {
  const s = store.value;
  if (!s) return "";
  return t("store.checked", { store: s.store.name ?? storeAddress(s.store), date: formatDay(s.checked_at) });
});

/** The fix dialog on the categories page, for the product's own hq id. */
const fixLink = computed(() => ({
  path: "/categories",
  query: { fix: String(detail.data.value?.product.hq_id ?? "") },
}));

/** The product's page on ah.nl. */
const ahUrl = computed(() => `https://www.ah.nl/producten/product/wi${webshopId.value}`);

const chipClass = "rounded-full border border-line bg-raised px-sm text-[13px]";
</script>

<template>
  <div class="flex flex-col gap-lg">
    <ScopeSwitcher />

    <Banner v-if="detail.error.value" tone="warning">{{ t("product.loadError") }}</Banner>

    <template v-else-if="detail.data.value">
      <div class="flex items-start gap-lg">
        <img
          v-if="detail.data.value.product.image_url"
          :src="detail.data.value.product.image_url"
          :alt="detail.data.value.product.title"
          class="card size-24 shrink-0 bg-white object-contain p-xs"
        />
        <div class="min-w-0">
          <h1 class="text-[22px] font-bold leading-tight">{{ detail.data.value.product.title }}</h1>
          <p v-if="detail.data.value.product.brand" class="text-muted">
            {{ detail.data.value.product.brand }}
          </p>
          <p v-if="detail.data.value.product.sales_unit_size" class="text-muted">
            {{ detail.data.value.product.sales_unit_size }}
          </p>
          <p v-if="categoryPath" data-test="category-path" class="mt-xs text-[13px] text-muted">
            <template v-for="(node, i) in detail.data.value.product.category_path" :key="node.id">
              <span v-if="i > 0" aria-hidden="true"> › </span>
              <RouterLink :to="{ path: '/products', query: { scope, taxonomy: String(node.id) } }" class="hover:text-accent hover:underline">
                {{ node.name }}
              </RouterLink>
            </template>
            <template v-if="detail.data.value.product.category_estimated">
              {{ " " }}<EstimatedBadge :from="detail.data.value.product.estimated_from" />
              {{ " " }}<RouterLink data-test="fix-category" :to="fixLink" class="text-accent hover:underline">
                {{ t("estimate.fix") }}
              </RouterLink>
            </template>
          </p>
          <div
            v-if="availabilityText || store || facts?.nutri_score || facts?.flags.length"
            data-test="product-labels"
            class="mt-xs flex flex-wrap gap-xs"
          >
            <span
              v-if="availabilityText"
              data-test="availability"
              class="rounded-full bg-warn-soft px-sm text-[13px] font-semibold text-warn"
            >
              {{ availabilityText }}
            </span>
            <span
              v-if="store"
              data-test="in-store"
              :title="storeTitle"
              :class="store.in_store ? 'border-transparent bg-accent-soft font-semibold text-accent-strong' : 'text-muted'"
              class="rounded-full border border-line px-sm text-[13px]"
            >
              {{ storeText }}
            </span>
            <span v-if="facts?.nutri_score" data-test="nutri-score" :class="chipClass" class="font-semibold">
              {{ t("productFacts.nutriScore", { score: facts.nutri_score }) }}
            </span>
            <span v-for="flag in facts?.flags ?? []" :key="flag" data-test="flag" :class="chipClass" class="text-muted">
              {{ t(`productFacts.flags.${flag}`) }}
            </span>
          </div>
          <p v-if="todayText" data-test="today-price" class="mt-sm text-[14px]">{{ todayText }}</p>
          <p v-if="todayOfferText" data-test="today-offer" class="text-[14px] font-medium text-down">{{ todayOfferText }}</p>
          <p v-if="personalText" data-test="personal-offer" class="text-[14px] font-medium text-accent">{{ personalText }}</p>
        </div>
      </div>

      <ProductFactsPanel v-if="facts" :facts="facts" />

      <div v-if="purchases.length === 0" class="flex flex-col items-center gap-sm">
        <EmptyState
          class="w-full"
          :title="t('product.empty.title')"
          :body="t('product.empty.body')"
        />
        <a
          :href="ahUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="font-medium text-accent hover:underline"
          data-test="ah-link"
        >
          {{ t("product.viewOnAh") }}<span class="sr-only"> ({{ t("savings.opensAh") }})</span>
        </a>
      </div>

      <template v-else>
        <Panel :title="t('product.history')">
          <template v-if="canSwitch && priceUnit" #actions>
            <div class="segmented text-[13px]" role="group" :aria-label="t('product.basis.group')">
              <button
                type="button"
                data-test="basis-unit"
                :aria-pressed="basis === 'unit'"
                class="segment"
                @click="chosenBasis = 'unit'"
              >
                {{ t(`product.basis.${priceUnit}`) }}
              </button>
              <button
                type="button"
                data-test="basis-size"
                :aria-pressed="basis === 'size'"
                class="segment"
                @click="chosenBasis = 'size'"
              >
                {{ basisLabel }}
              </button>
            </div>
          </template>
          <EChart v-if="chart" :option="chart" height="280px" />
          <p v-if="hiddenCount > 0" data-test="chart-hidden" class="mt-sm text-[13px] text-muted">
            {{ t("product.chartHidden", { n: hiddenCount }, hiddenCount) }}
          </p>
        </Panel>

        <Panel :title="t('product.purchases')">
          <DataTable :columns="columns" :rows="rows">
            <template #cell-date="{ row }">
              <RouterLink
                data-test="purchase-receipt"
                :to="{ path: `/receipts/${row.receiptId}`, query: { scope } }"
                class="font-medium text-accent hover:underline"
              >
                {{ row.date }}
              </RouterLink>
              <TagChip v-if="row.excluded" data-test="excluded-chip" tone="warn" class="ml-xs">{{ t("product.excluded") }}</TagChip>
            </template>
          </DataTable>
        </Panel>
      </template>
    </template>
  </div>
</template>
