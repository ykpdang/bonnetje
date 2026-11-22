<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getSavings } from "../../api/endpoints";
import { useAsync } from "../../composables/useAsync";
import { listShares } from "../../lib/aggregate";
import { formatEuro } from "../../lib/format";
import { savedShare, shownKinds } from "../../lib/savings";
import ListRow from "../ListRow.vue";
import Panel from "../Panel.vue";

/**
 * What discounts saved in the shown period, split by kind, with a link to the
 * details on the Bonus page. It reloads when a sync finishes.
 */
const props = defineProps<{ scope: string; from: string; to: string; periodLabel: string; detailsTo: RouteLocationRaw }>();

const { t } = useI18n();

const savings = useAsync(
  () => getSavings(props.scope, props.from, props.to),
  [() => props.scope, () => props.from, () => props.to],
  "finished",
);

const shown = computed(() => {
  const s = savings.data.value;
  if (!s) return null;
  const pct = savedShare(s);
  const before = s.previous_year.saved_cents;
  const kinds = shownKinds(s);
  const shares = listShares(kinds.map((k) => k.saved_cents));
  return {
    total: formatEuro(s.saved_cents),
    sub: [t("bonus.saved.inPeriod", { period: props.periodLabel }), ...(pct !== null ? [t("bonus.saved.ofSpent", { pct })] : [])].join(" · "),
    rows: kinds.map((k, i) => ({
      kind: k.kind,
      label: t(`bonus.kinds.${k.kind}`),
      value: formatEuro(k.saved_cents),
      share: shares[i],
    })),
    lastYear: before > 0 ? t("bonus.saved.lastYear", { amount: formatEuro(before) }) : t("bonus.saved.noLastYear"),
    empty: s.saved_cents === 0,
  };
});
</script>

<template>
  <Panel data-test="saved" :title="t('bonus.saved.title')" :more-to="detailsTo" :more-label="t('bonus.saved.details')">
    <p v-if="savings.error.value" class="text-muted">{{ t("bonus.saved.loadError") }}</p>
    <template v-else-if="shown">
      <p data-test="saved-total" class="text-[24px] font-bold tabular-nums">{{ shown.total }}</p>
      <p class="text-[13px] text-muted">{{ shown.sub }}</p>
      <p v-if="shown.empty" data-test="saved-empty" class="mt-md text-muted">{{ t("bonus.saved.empty") }}</p>
      <div v-else class="mt-md">
        <ListRow
          v-for="r in shown.rows"
          :key="r.kind"
          data-test="saved-kind"
          :label="r.label"
          :value="r.value"
          :share="r.share"
        />
      </div>
      <p data-test="saved-last-year" class="mt-sm text-[13px] text-muted">{{ shown.lastYear }}</p>
    </template>
  </Panel>
</template>
