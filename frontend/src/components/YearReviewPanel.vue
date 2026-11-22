<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getYearReview } from "../api/endpoints";
import { useAsync } from "../composables/useAsync";
import { formatChange, formatEuro } from "../lib/format";
import ChangeBadge from "./ChangeBadge.vue";
import Panel from "./Panel.vue";

/** A year's total, receipts and average receipt against the year before, with a link to the year review. */
const props = defineProps<{ scope: string; year: number }>();

const { t } = useI18n();

const review = useAsync(() => getYearReview(props.scope, props.year), [() => props.scope, () => props.year], true);

const link = computed<RouteLocationRaw>(() => ({
  path: "/year",
  query: { scope: props.scope, period: "year", date: `${props.year}-01-01` },
}));

const shown = computed(() => {
  const r = review.data.value;
  if (!r || r.year !== props.year) return null;
  const prev = r.previous;
  const change = (now: number | null, before: number | null | undefined) =>
    prev && now !== null && before ? formatChange((now - before) / before) : undefined;
  return [
    { key: "total", label: t("year.total"), value: formatEuro(r.total_cents), change: change(r.total_cents, prev?.total_cents) },
    { key: "receipts", label: t("year.receipts"), value: String(r.receipt_count), change: change(r.receipt_count, prev?.receipt_count) },
    {
      key: "average",
      label: t("year.average"),
      value: r.average_receipt_cents === null ? "—" : formatEuro(r.average_receipt_cents),
      change: change(r.average_receipt_cents, prev?.average_receipt_cents),
    },
  ];
});
</script>

<template>
  <Panel data-test="year-review" :title="t('year.title', { year })">
    <dl v-if="shown" class="grid grid-cols-3 gap-md">
      <div v-for="s in shown" :key="s.key" class="min-w-0">
        <dt class="caps truncate text-muted">{{ s.label }}</dt>
        <dd class="mt-xs text-[18px] font-bold tabular-nums">{{ s.value }}</dd>
        <dd v-if="s.change"><ChangeBadge :change="s.change" /></dd>
      </div>
    </dl>
    <RouterLink
      data-test="year-review-link"
      :to="link"
      class="mt-auto self-center pt-md text-[13px] font-semibold text-accent hover:underline"
    >
      {{ t("year.open") }} <span aria-hidden="true">→</span>
    </RouterLink>
  </Panel>
</template>
