<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getOffers } from "../../api/endpoints";
import type { StapleOffer } from "../../api/types";
import { useAsync } from "../../composables/useAsync";
import { formatEuro } from "../../lib/format";
import { offerPrice } from "../../lib/savings";
import AppButton from "../AppButton.vue";
import Panel from "../Panel.vue";

/**
 * Current offers on the products the scope buys regularly, biggest first.
 * Compact, for the overview, it shows the first few with a link to all of
 * them; otherwise it pages through all. It reloads when a sync finishes.
 */
const props = defineProps<{ scope: string; compact?: boolean; moreTo?: RouteLocationRaw }>();

const COMPACT_SIZE = 5;
const PAGE_SIZE = 20;

const { t } = useI18n();
const size = computed(() => (props.compact ? COMPACT_SIZE : PAGE_SIZE));

const offers = useAsync(() => getOffers(props.scope, 0, size.value), [() => props.scope, size], "finished");
const more = ref<StapleOffer[]>([]);
const loadingMore = ref(false);
// The first page was loaded again (another scope, or after a sync): drop the extra pages.
watch(() => offers.data.value, () => (more.value = []));
const items = computed(() => [...(offers.data.value?.items ?? []), ...more.value]);

async function showMore() {
  const at = props.scope;
  loadingMore.value = true;
  try {
    const next = await getOffers(at, items.value.length, PAGE_SIZE);
    if (at === props.scope) more.value = [...more.value, ...next.items];
  } finally {
    loadingMore.value = false;
  }
}

const productLink = (o: StapleOffer): RouteLocationRaw => ({ path: `/products/${o.webshop_id}`, query: { scope: props.scope } });

function details(o: StapleOffer): string {
  const parts = [o.label, o.offer_title, o.sales_unit_size].filter((p): p is string => !!p);
  if (!props.compact) parts.push(t("bonus.offers.bought", { n: o.days_bought }, o.days_bought));
  return parts.join(" · ");
}

function value(o: StapleOffer): string {
  const price = offerPrice(o);
  if (price !== null) return t("bonus.offers.now", { price: formatEuro(price) });
  return o.share !== null ? t("bonus.offers.off", { pct: Math.round(o.share * 100) }) : "";
}

const emptyText = computed(() => {
  const d = offers.data.value;
  if (!d || d.total > 0) return null;
  return d.staples === 0 ? t("bonus.offers.noStaples") : t("bonus.offers.none");
});
const showAll = computed(() => props.compact && (offers.data.value?.total ?? 0) > 0);
</script>

<template>
  <Panel
    data-test="offers"
    :title="compact ? t('bonus.offers.title') : t('bonus.offers.fullTitle')"
    :more-to="showAll ? moreTo : undefined"
    :more-label="t('bonus.offers.all')"
  >
    <p v-if="!compact" class="mb-md text-muted">{{ t("bonus.offers.intro") }}</p>
    <p v-if="offers.error.value" class="text-muted">{{ t("bonus.offers.loadError") }}</p>
    <p v-else-if="emptyText" data-test="offers-empty" class="text-muted">{{ emptyText }}</p>
    <template v-else-if="offers.data.value">
      <ul :class="{ 'opacity-50': offers.loading.value }">
        <li v-for="o in items" :key="o.webshop_id" data-test="offer" class="border-b border-line py-sm last:border-b-0">
          <div class="flex min-w-0 items-center gap-md">
            <img
              v-if="o.image_url"
              :src="o.image_url"
              alt=""
              loading="lazy"
              class="size-8 shrink-0 rounded-base bg-white object-contain p-[2px]"
            />
            <span v-else class="size-8 shrink-0 rounded-base bg-surface" aria-hidden="true" />
            <span class="min-w-0 flex-1">
              <span class="flex min-w-0 items-center gap-sm">
                <RouterLink :to="productLink(o)" data-test="offer-link" class="min-w-0 truncate font-medium hover:text-accent hover:underline">
                  {{ o.title }}
                </RouterLink>
                <span
                  data-test="offer-kind"
                  class="shrink-0 rounded-full bg-accent-soft px-sm text-[12px] font-semibold text-accent-strong"
                >{{ t(`bonus.offers.kinds.${o.kind}`) }}</span>
              </span>
              <span class="block truncate text-[13px] text-muted" :title="details(o)">{{ details(o) }}</span>
            </span>
            <span class="shrink-0 text-right text-[14px] font-semibold tabular-nums text-down">{{ value(o) }}</span>
          </div>
        </li>
      </ul>
      <div v-if="!compact && items.length < offers.data.value.total" class="mt-md text-center">
        <AppButton data-test="offers-more" :disabled="loadingMore" @click="showMore">{{ t("bonus.offers.more") }}</AppButton>
      </div>
    </template>
  </Panel>
</template>
