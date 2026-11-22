<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useHousehold } from "../../composables/useHousehold";
import { useOverviewData } from "../../composables/useOverviewData";
import { useScope } from "../../composables/useScope";
import { listShares } from "../../lib/aggregate";
import { formatEuro } from "../../lib/format";
import ColumnLabels from "../ColumnLabels.vue";
import ListRow from "../ListRow.vue";
import Panel from "../Panel.vue";

/** What each member of a household spent in the period; hidden outside a household. */
const { t } = useI18n();
const { scope } = useScope();
const { isHousehold, memberNames } = useHousehold(scope);
const { view } = useOverviewData();

const members = computed(() => {
  const v = view.value;
  if (!v || !isHousehold.value) return null;
  const names = memberNames.value;
  const byUser = new Map<string, number>([...names.keys()].map((id) => [id, 0]));
  for (const r of v.currentReceipts) byUser.set(r.user_id, (byUser.get(r.user_id) ?? 0) + r.total_cents);
  const entries = [...byUser];
  const shares = listShares(entries.map(([, cents]) => cents));
  return entries
    .map(([id, cents], i) => ({
      id,
      name: names.get(id) ?? t("overview.formerMember"),
      cents,
      share: shares[i] ?? 0,
    }))
    .sort((a, b) => b.cents - a.cents || a.name.localeCompare(b.name));
});
</script>

<template>
  <Panel v-if="members" data-test="members" :title="t('overview.members')">
    <ColumnLabels :left="t('columns.member')" :right="t('columns.spent')" />
    <ListRow v-for="m in members" :key="m.id" :label="m.name" :value="formatEuro(m.cents)" :share="m.share" />
  </Panel>
</template>
