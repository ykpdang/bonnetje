<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getAnomalies } from "../api/endpoints";
import type { Finding } from "../api/types";
import { useAsync } from "../composables/useAsync";
import { periodQuery } from "../composables/useScope";
import { findingKey, findingText } from "../lib/findings";
import { monthOfWeek, type Period } from "../lib/periods";
import Panel from "./Panel.vue";

/**
 * The unusual things in a period. A week also shows the findings of its month
 * that the week does not already show, under "This month". A range has none.
 */
const props = defineProps<{ scope: string; period: Period }>();

const { t } = useI18n();

const periodKey = computed(() => `${props.period.kind}:${props.period.start}:${props.period.end}`);
const isRange = computed(() => props.period.kind === "range");

const findings = useAsync(
  async () => {
    const p = props.period;
    return p.kind === "range" ? [] : getAnomalies(props.scope, p.kind, p.start);
  },
  [() => props.scope, periodKey],
  true,
);
/** For a week: the month it belongs to. */
const findingsMonth = computed(() => (props.period.kind === "week" ? monthOfWeek(props.period) : null));
const monthFindings = useAsync(
  async () => {
    const m = findingsMonth.value;
    return m ? getAnomalies(props.scope, "month", m.start) : [];
  },
  [() => props.scope, periodKey],
  true,
);

const productLink = (webshopId: number): RouteLocationRaw => ({
  path: `/products/${webshopId}`,
  query: { scope: props.scope },
});

/**
 * What a finding links to: a spend finding to the period's receipts, a spike to
 * the category's products in the period, and the others to their product.
 */
function findingLink(f: Finding, p: Period): RouteLocationRaw {
  switch (f.kind) {
    case "spend_up":
      return { path: "/receipts", query: { scope: props.scope, ...periodQuery(p), excluded: "counted" } };
    case "category_spike":
      return { path: "/products", query: { scope: props.scope, group: f.group.key, from: p.start, to: p.end } };
    case "switched":
      return productLink(f.to_webshop_id);
    default:
      return productLink(f.webshop_id);
  }
}

const findingRow = (f: Finding, p: Period) => ({
  text: findingText(f, t, p),
  to: findingLink(f, p),
  // A switch is about two products; both get a link.
  switched:
    f.kind === "switched"
      ? {
          from: { title: f.from_title, to: productLink(f.from_webshop_id) },
          to: { title: f.to_title, to: productLink(f.to_webshop_id) },
        }
      : null,
});

const sections = computed(() => {
  const own = findings.data.value ?? [];
  const out = [{ key: "period", heading: null as string | null, rows: own.map((f) => findingRow(f, props.period)) }];
  const month = findingsMonth.value;
  if (month) {
    const shown = new Set(own.map(findingKey));
    const rest = (monthFindings.data.value ?? []).filter((f) => {
      const key = findingKey(f);
      return key === null || !shown.has(key);
    });
    if (rest.length) out.push({ key: "month", heading: t("overview.thisMonth"), rows: rest.map((f) => findingRow(f, month)) });
  }
  return out;
});
const loading = computed(() => findings.loading.value || monthFindings.loading.value);
const failed = computed(() => findings.error.value !== null || monthFindings.error.value !== null);
</script>

<template>
  <Panel data-test="findings" :title="t('overview.unusual')">
    <p v-if="isRange" data-test="findings-range" class="text-muted">{{ t("overview.noFindingsForRange") }}</p>
    <p v-else-if="failed" class="text-muted">{{ t("overview.findingsError") }}</p>
    <p v-else-if="loading" role="status" class="text-muted">{{ t("overview.findingsLoading") }}</p>
    <template v-else>
      <section v-for="s in sections" :key="s.key" :class="{ 'mt-md': s.heading }">
        <h3 v-if="s.heading" class="caps mb-xs text-muted">{{ s.heading }}</h3>
        <p v-if="s.rows.length === 0" class="text-muted">{{ t("overview.nothingUnusual") }}</p>
        <ul v-else>
          <li v-for="(f, i) in s.rows" :key="i" class="border-b border-line py-sm last:border-b-0">
            <template v-if="f.switched">
              <span>{{ f.text }}</span>
              <i18n-t
                keypath="overview.switchedLinks"
                scope="global"
                tag="span"
                class="block text-[13px] text-muted"
                data-test="switched-links"
              >
                <template #from>
                  <RouterLink :to="f.switched.from.to" class="font-medium text-accent hover:underline">{{
                    f.switched.from.title
                  }}</RouterLink>
                </template>
                <template #to>
                  <RouterLink :to="f.switched.to.to" class="font-medium text-accent hover:underline">{{
                    f.switched.to.title
                  }}</RouterLink>
                </template>
              </i18n-t>
            </template>
            <RouterLink v-else :to="f.to" class="hover:text-accent hover:underline">{{ f.text }}</RouterLink>
          </li>
        </ul>
      </section>
    </template>
  </Panel>
</template>
