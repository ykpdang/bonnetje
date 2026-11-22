<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { getInflation } from "../api/endpoints";
import { useAsync } from "../composables/useAsync";
import { unitPrice } from "../lib/findings";
import { formatChange, formatRange } from "../lib/format";
import { inflationText } from "../lib/insights";
import ListRow from "./ListRow.vue";
import Panel from "./Panel.vue";

/**
 * Personal inflation for a month or a year: what a fixed basket of regular
 * products costs over the last 3 months of the period against the same days a year
 * earlier. Shows nothing when the basket is too small to say. It reloads when a
 * sync finishes, not on each bump of its progress.
 */
const props = defineProps<{ scope: string; kind: "month" | "year"; date: string }>();

const { t } = useI18n();

const inflation = useAsync(
  () => getInflation(props.scope, props.kind, props.date),
  [() => props.scope, () => props.kind, () => props.date],
  "finished",
);

const shown = computed(() => {
  const i = inflation.data.value;
  if (!i) return null;
  return {
    headline: inflationText(i.change, t),
    basis: t("inflation.basis", {
      n: i.products,
      now: formatRange(i.current_from, i.current_to),
      before: formatRange(i.base_from, i.base_to),
    }),
    rows: i.contributors.map((c) => ({
      key: c.webshop_id,
      label: c.title,
      value: `${unitPrice(c.before_cents, c.unit, t)} → ${unitPrice(c.now_cents, c.unit, t)}`,
      change: formatChange(c.change),
      to: { path: `/products/${c.webshop_id}`, query: { scope: props.scope } },
    })),
  };
});
</script>

<template>
  <Panel v-if="shown" data-test="inflation" :title="t('inflation.title')">
    <p data-test="inflation-headline" class="font-medium">{{ shown.headline }}</p>
    <p class="mt-xs text-[13px] text-muted">{{ shown.basis }}</p>
    <template v-if="shown.rows.length">
      <h3 class="caps mb-xs mt-lg text-muted">{{ t("inflation.contributors") }}</h3>
      <ListRow
        v-for="r in shown.rows"
        :key="r.key"
        data-test="inflation-row"
        :label="r.label"
        :value="r.value"
        :change="r.change"
        :to="r.to"
      />
    </template>
  </Panel>
</template>
