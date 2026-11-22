<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { getBasketNow } from "../../api/endpoints";
import type { BasketLine, UncoveredReason } from "../../api/types";
import { useAsync } from "../../composables/useAsync";
import { useToday } from "../../composables/useToday";
import { formatChange, formatEuro, formatNumber, formatPeriod } from "../../lib/format";
import { isDay, periodFor, shiftPeriod } from "../../lib/periods";
import AppButton from "../AppButton.vue";
import Banner from "../Banner.vue";
import ChangeBadge from "../ChangeBadge.vue";
import Panel from "../Panel.vue";

/**
 * What a past month's or year's shopping would cost at today's shelf prices.
 * The period is kept in the URL as `period` (month or year) and `date`.
 */
const props = defineProps<{ scope: string }>();

const PAGE_SIZE = 20;
const KINDS = ["month", "year"] as const;
type Kind = (typeof KINDS)[number];

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const today = useToday();

const first = (v: unknown) => (Array.isArray(v) ? v[0] : v) as string | undefined;
const kind = computed<Kind>(() => (first(route.query.period) === "year" ? "year" : "month"));
const date = computed(() => {
  const v = first(route.query.date);
  return isDay(v) ? v : today.value;
});
const period = computed(() => periodFor(kind.value, date.value));
const isCurrent = computed(() => period.value.end >= today.value);

function show(next: { period: Kind; date: string }) {
  void router.push({ query: { ...route.query, ...next } });
}
const step = (n: number) => show({ period: kind.value, date: shiftPeriod(period.value, n).start });

const key = computed(() => `${props.scope}|${period.value.kind}|${period.value.start}`);
const basket = useAsync(() => getBasketNow(props.scope, kind.value, period.value.start, 0, PAGE_SIZE), [key]);

const more = ref<BasketLine[]>([]);
const loadingMore = ref(false);
watch(key, () => (more.value = []));
const lines = computed(() => [...(basket.data.value?.lines ?? []), ...more.value]);

async function showMore() {
  const at = key.value;
  loadingMore.value = true;
  try {
    const next = await getBasketNow(props.scope, kind.value, period.value.start, lines.value.length, PAGE_SIZE);
    if (at === key.value) more.value = [...more.value, ...next.lines];
  } finally {
    loadingMore.value = false;
  }
}

const empty = computed(() => {
  const b = basket.data.value;
  return b !== null && b.paid_cents === 0 && b.uncovered.length === 0;
});
const change = computed(() => formatChange(basket.data.value?.change ?? null));
const coverage = computed(() => {
  const c = basket.data.value?.coverage;
  return c === null || c === undefined ? null : Math.round(c * 100);
});

function signed(cents: number): string {
  return cents > 0 ? `+${formatEuro(cents)}` : cents < 0 ? `−${formatEuro(-cents)}` : formatEuro(0);
}

function amount(line: BasketLine): string {
  return line.weight_kg !== null
    ? t("savings.basket.weight", { kg: formatNumber(Math.round(line.weight_kg * 1000) / 1000) })
    : t("savings.basket.items", { n: formatNumber(line.quantity) }, Math.round(line.quantity));
}

const reasonText = (reason: UncoveredReason) => t(`savings.basket.reasons.${reason}`);
</script>

<template>
  <Panel :title="t('savings.basket.title')">
    <template #actions>
      <div class="segmented" role="group" :aria-label="t('savings.basket.kind')">
        <button
          v-for="k in KINDS"
          :key="k"
          type="button"
          class="segment"
          :data-test="`basket-${k}`"
          :aria-pressed="kind === k"
          @click="show({ period: k, date: period.start })"
        >
          {{ t(`periodPicker.${k}`) }}
        </button>
      </div>
    </template>
    <p class="mb-md text-muted">{{ t("savings.basket.intro") }}</p>
    <div class="mb-md flex items-center gap-sm">
      <button
        type="button"
        class="rounded-base border border-line bg-raised px-sm py-xs hover:border-edge"
        data-test="basket-prev"
        :aria-label="t('periodPicker.previous')"
        @click="step(-1)"
      >
        <span aria-hidden="true">‹</span>
      </button>
      <span class="min-w-[9rem] text-center font-semibold" data-test="basket-period" aria-live="polite">{{ formatPeriod(period) }}</span>
      <button
        type="button"
        class="rounded-base border border-line bg-raised px-sm py-xs hover:border-edge disabled:cursor-not-allowed disabled:opacity-40"
        data-test="basket-next"
        :aria-label="t('periodPicker.next')"
        :disabled="isCurrent"
        @click="step(1)"
      >
        <span aria-hidden="true">›</span>
      </button>
    </div>

    <Banner v-if="basket.error.value" tone="warning">{{ t("savings.basket.loadError") }}</Banner>
    <template v-else-if="basket.data.value">
      <p v-if="empty" class="text-muted" data-test="basket-empty">{{ t("savings.basket.empty") }}</p>
      <div v-else class="flex flex-col gap-md" :class="{ 'opacity-50': basket.loading.value }">
        <dl class="grid grid-cols-2 gap-sm md:grid-cols-3" data-test="basket-totals">
          <div class="rounded-base bg-surface px-md py-sm">
            <dt class="text-[13px] text-muted">{{ t("savings.basket.then") }}</dt>
            <dd class="text-[20px] font-bold tabular-nums">{{ formatEuro(basket.data.value.paid_cents) }}</dd>
          </div>
          <div class="rounded-base bg-surface px-md py-sm">
            <dt class="text-[13px] text-muted">{{ t("savings.basket.now") }}</dt>
            <dd class="text-[20px] font-bold tabular-nums" data-test="basket-now">{{ formatEuro(basket.data.value.now_cents) }}</dd>
          </div>
          <div class="col-span-2 rounded-base bg-surface px-md py-sm md:col-span-1">
            <dt class="text-[13px] text-muted">{{ t("savings.basket.difference") }}</dt>
            <dd class="flex items-center gap-sm text-[20px] font-bold tabular-nums">
              <span data-test="basket-difference">{{ signed(basket.data.value.difference_cents) }}</span>
              <ChangeBadge :change="change" />
            </dd>
          </div>
        </dl>
        <p v-if="coverage !== null" class="text-[14px]" data-test="basket-coverage">
          {{ t("savings.basket.coverage", { pct: coverage }) }}
          <template v-if="basket.data.value.uncovered.length">
            {{ t("savings.basket.notCounted", { amount: formatEuro(basket.data.value.uncovered_paid_cents) }) }}
          </template>
        </p>

        <ul v-if="lines.length" data-test="basket-lines">
          <li v-for="line in lines" :key="line.webshop_id" class="border-b border-line py-sm last:border-b-0">
            <div class="flex min-w-0 items-center gap-md">
              <span class="min-w-0 flex-1">
                <RouterLink
                  :to="{ path: `/products/${line.webshop_id}`, query: { scope } }"
                  class="block truncate hover:text-accent hover:underline"
                >{{ line.title }}</RouterLink>
                <span class="block truncate text-[13px] text-muted">
                  {{ amount(line) }} · {{ t("savings.basket.lineThen", { amount: formatEuro(line.paid_cents) }) }}
                </span>
              </span>
              <span class="shrink-0 text-right tabular-nums">
                <span class="block font-semibold">{{ formatEuro(line.now_cents) }}</span>
                <span class="block text-[13px]" :class="line.difference_cents > 0 ? 'text-up' : line.difference_cents < 0 ? 'text-down' : 'text-muted'">
                  {{ signed(line.difference_cents) }}
                </span>
              </span>
            </div>
          </li>
        </ul>
        <div v-if="lines.length < basket.data.value.lines_total" class="text-center">
          <AppButton data-test="basket-more" :disabled="loadingMore" @click="showMore">{{ t("products.more") }}</AppButton>
        </div>

        <details v-if="basket.data.value.uncovered.length" class="rounded-base bg-surface px-md py-sm" data-test="basket-uncovered">
          <summary class="cursor-pointer font-medium">
            {{ t("savings.basket.uncoveredTitle", { n: basket.data.value.uncovered.length }, basket.data.value.uncovered.length) }}
          </summary>
          <p class="mt-sm text-[13px] text-muted">{{ t("savings.basket.uncoveredHelp") }}</p>
          <ul class="mt-sm">
            <li
              v-for="u in basket.data.value.uncovered"
              :key="u.hq_id"
              class="flex items-center gap-md border-b border-line py-xs last:border-b-0"
            >
              <span class="min-w-0 flex-1">
                <span class="block truncate">{{ u.title ?? u.name }}</span>
                <span class="block text-[13px] text-muted">{{ reasonText(u.reason) }}</span>
              </span>
              <span class="shrink-0 tabular-nums">{{ formatEuro(u.paid_cents) }}</span>
            </li>
          </ul>
        </details>
      </div>
    </template>
  </Panel>
</template>
