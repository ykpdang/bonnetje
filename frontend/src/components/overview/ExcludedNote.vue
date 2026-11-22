<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { getReceipts } from "../../api/endpoints";
import { useAsync } from "../../composables/useAsync";
import { periodQuery } from "../../composables/useScope";
import { formatEuro } from "../../lib/format";
import type { Period } from "../../lib/periods";

/** A note that some of the period's receipts are left out of the numbers, with a link to them. */
const props = defineProps<{ scope: string; period: Period }>();

const { t } = useI18n();

const excluded = useAsync(
  () => getReceipts(props.scope, props.period.start, props.period.end, { excluded: "only" }),
  [() => props.scope, () => props.period.start, () => props.period.end],
  true,
);

const note = computed(() => {
  const found = excluded.data.value ?? [];
  if (found.length === 0) return null;
  const amount = formatEuro(found.reduce((s, r) => s + r.total_cents, 0));
  return {
    text: t("overview.excludedNote", { n: found.length, amount }, found.length),
    to: { path: "/receipts", query: { scope: props.scope, ...periodQuery(props.period), excluded: "only" } },
  };
});
</script>

<template>
  <p v-if="note" data-test="excluded-note" class="text-[13px] text-muted">
    {{ note.text }} —
    <RouterLink :to="note.to" class="font-semibold text-accent hover:underline">{{ t("overview.excludedShow") }}</RouterLink>
  </p>
</template>
