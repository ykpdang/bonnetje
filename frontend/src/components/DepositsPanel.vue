<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { getDeposits } from "../api/endpoints";
import { useAsync } from "../composables/useAsync";
import { formatDay, formatEuro } from "../lib/format";
import { depositText } from "../lib/insights";
import Panel from "./Panel.vue";

/**
 * Deposits (statiegeld) paid and returned in some days, and the deposit still
 * out up to the last day. Hidden when there were no deposits at all.
 */
const props = defineProps<{ scope: string; from: string; to: string }>();

const { t } = useI18n();

const deposits = useAsync(
  () => getDeposits(props.scope, props.from, props.to),
  [() => props.scope, () => props.from, () => props.to],
  true,
);

const shown = computed(() => {
  const d = deposits.data.value;
  if (!d || (d.paid_cents === 0 && d.returned_cents === 0 && !d.balance_cents)) return null;
  return {
    paid: formatEuro(d.paid_cents),
    returned: d.tracked_since === null ? "—" : formatEuro(d.returned_cents),
    balance: d.balance_cents === null ? null : depositText(d.balance_cents, t),
    note: d.tracked_since === null ? t("deposits.untracked") : t("deposits.since", { date: formatDay(d.tracked_since) }),
  };
});
</script>

<template>
  <Panel v-if="shown" data-test="deposits" :title="t('deposits.title')">
    <p v-if="shown.balance" data-test="deposits-balance" class="font-medium">{{ shown.balance }}</p>
    <dl class="mt-md grid grid-cols-2 gap-lg">
      <div>
        <dt class="caps text-muted">{{ t("deposits.paid") }}</dt>
        <dd data-test="deposits-paid" class="mt-xs text-[20px] font-bold tabular-nums">{{ shown.paid }}</dd>
      </div>
      <div>
        <dt class="caps text-muted">{{ t("deposits.returned") }}</dt>
        <dd data-test="deposits-returned" class="mt-xs text-[20px] font-bold tabular-nums">{{ shown.returned }}</dd>
      </div>
    </dl>
    <p class="mt-md text-[13px] text-muted">{{ shown.note }}</p>
  </Panel>
</template>
