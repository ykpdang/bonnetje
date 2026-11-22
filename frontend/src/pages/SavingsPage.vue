<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter, type RouteLocationRaw } from "vue-router";
import {
  getCatalogue,
  getCheaper,
  getHealthier,
  getHiddenSuggestions,
  hideSuggestion,
  showSuggestion,
} from "../api/endpoints";
import type {
  CheaperAlternative,
  CheaperItem,
  CheaperList,
  HealthierAlternative,
  HealthierItem,
  HealthierList,
  HiddenSuggestion,
  OfferedProduct,
  PriceBasis,
} from "../api/types";
import AppButton from "../components/AppButton.vue";
import Banner from "../components/Banner.vue";
import EmptyState from "../components/EmptyState.vue";
import Panel from "../components/Panel.vue";
import ProductTabs from "../components/ProductTabs.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import BasketNowPanel from "../components/savings/BasketNowPanel.vue";
import HiddenSuggestions from "../components/savings/HiddenSuggestions.vue";
import ProductLine from "../components/savings/ProductLine.vue";
import { useAsync } from "../composables/useAsync";
import { useScope } from "../composables/useScope";
import { catalogueLine } from "../lib/catalogue";
import { formatEuro, formatRange, formatWholeEuro } from "../lib/format";

const PAGE_SIZE = 20;
const VIEWS = ["cheaper", "healthier"] as const;
type View = (typeof VIEWS)[number];
/** How much dearer a healthier product may be, as a share of the price. */
const TOLERANCES = [0, 0.05, 0.1, 0.2];
const DEFAULT_TOLERANCE = 0.1;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { scope, resetOnNotFound } = useScope();

const first = (v: unknown) => (Array.isArray(v) ? v[0] : v) as string | undefined;
const view = computed<View>(() => (first(route.query.view) === "healthier" ? "healthier" : "cheaper"));
const tolerance = computed(() => {
  const n = Number(first(route.query.tolerance));
  return TOLERANCES.includes(n) ? n : DEFAULT_TOLERANCE;
});

function setQuery(patch: Record<string, string>) {
  void router.push({ query: { ...route.query, ...patch } });
}

// ---- the catalogue's state ----

const catalogue = useAsync(() => getCatalogue());
const catalogueStatus = computed(() => (catalogue.data.value ? catalogueLine(catalogue.data.value) : null));

// ---- alternatives ----

const key = computed(() => `${scope.value}|${view.value}|${tolerance.value}`);
const load = (offset: number): Promise<CheaperList | HealthierList> =>
  view.value === "cheaper"
    ? getCheaper(scope.value, offset, PAGE_SIZE)
    : getHealthier(scope.value, tolerance.value, offset, PAGE_SIZE);

const list = useAsync(() => load(0), [key], "finished");
resetOnNotFound(list.error);
const more = ref<(CheaperItem | HealthierItem)[]>([]);
const loadingMore = ref(false);
watch(key, () => (more.value = []));
const items = computed(() => [...(list.data.value?.items ?? []), ...more.value]);

async function showMore() {
  const at = key.value;
  loadingMore.value = true;
  try {
    const next = await load(items.value.length);
    if (at === key.value) more.value = [...more.value, ...next.items];
  } finally {
    loadingMore.value = false;
  }
}

/** What switching to the best same-kind product of every item saves; cheaper view only. */
const yearlySaving = computed(() => {
  const d = list.data.value;
  return d && "yearly_saving_cents" in d ? d.yearly_saving_cents : 0;
});

// ---- hidden suggestions ----

type Item = CheaperItem | HealthierItem;
type Alt = CheaperAlternative | HealthierAlternative;

const hidden = useAsync(() => getHiddenSuggestions());
/** Suggestions hidden on this page, shown with Undo in their place until the list reloads. */
const justHidden = ref(new Set<string>());
const changing = ref(false);
const changeFailed = ref(false);
const pairKey = (item: Item, alt: Alt) => `${item.product.webshop_id}:${alt.product.webshop_id}`;

function markHidden(key: string, on: boolean) {
  const next = new Set(justHidden.value);
  if (on) next.add(key);
  else next.delete(key);
  justHidden.value = next;
}

async function change(run: () => Promise<void>) {
  changing.value = true;
  changeFailed.value = false;
  try {
    await run();
  } catch {
    changeFailed.value = true;
  } finally {
    changing.value = false;
  }
}

/** What the always-present live region says after a hide or an undo. */
const announcement = ref("");

const hide = (item: Item, alt: Alt) =>
  change(async () => {
    await hideSuggestion(item.product.webshop_id, alt.product.webshop_id);
    markHidden(pairKey(item, alt), true);
    announcement.value = t("savings.hiddenAnnounce", { title: alt.product.title });
    void hidden.reload();
  });

const undo = (item: Item, alt: Alt) =>
  change(async () => {
    await showSuggestion(item.product.webshop_id, alt.product.webshop_id);
    markHidden(pairKey(item, alt), false);
    announcement.value = t("savings.shownAnnounce", { title: alt.product.title });
    void hidden.reload();
  });

const showAgain = (h: HiddenSuggestion) =>
  change(async () => {
    await showSuggestion(h.webshop_id, h.alternative_webshop_id);
    markHidden(`${h.webshop_id}:${h.alternative_webshop_id}`, false);
    more.value = [];
    await Promise.all([hidden.reload(), list.reload()]);
  });

// ---- display ----

function perBasis(cents: number, basis: PriceBasis): string {
  return t(`savings.per.${basis}`, { amount: formatEuro(cents) });
}

const ownLink = (p: OfferedProduct): RouteLocationRaw => ({ path: `/products/${p.webshop_id}`, query: { scope: scope.value } });

function itemDetails(item: CheaperItem | HealthierItem): string {
  const parts = [t("savings.youPay", { price: perBasis(item.price_cents, item.basis) })];
  if (item.product.sales_unit_size) parts.unshift(item.product.sales_unit_size);
  parts.push(t("savings.perYear", { amount: formatWholeEuro(item.yearly_spend_cents) }));
  return parts.join(" · ");
}

function altDetails(product: OfferedProduct, priceCents: number, basis: PriceBasis, extra?: string): string {
  const parts = [perBasis(priceCents, basis)];
  if (product.sales_unit_size) parts.unshift(product.sales_unit_size);
  if (extra) parts.push(extra);
  return parts.join(" · ");
}

function priceChange(change: number): string {
  const pct = Math.round(Math.abs(change) * 100);
  if (pct === 0) return t("savings.samePrice");
  return change < 0 ? t("savings.cheaperBy", { pct }) : t("savings.dearerBy", { pct });
}

const isCheaperAlt = (alt: Alt): alt is CheaperAlternative => "yearly_saving_cents" in alt;

function altValue(alt: Alt): string {
  return isCheaperAlt(alt)
    ? t("savings.saves", { amount: formatWholeEuro(alt.yearly_saving_cents) })
    : t("savings.gradesBetter", { n: alt.grades_better }, alt.grades_better);
}

function altLine(item: Item, alt: Alt): string {
  const extra = isCheaperAlt(alt) ? undefined : priceChange(alt.price_change);
  return altDetails(alt.product, alt.price_cents, item.basis, extra);
}

function othersLabel(item: Item): string {
  const n = item.others_total;
  return item.category
    ? t("savings.others", { n, category: item.category }, n)
    : t("savings.othersNoCategory", { n }, n);
}

const windowText = computed(() => {
  const d = list.data.value;
  return d ? t("savings.window", { range: formatRange(d.window_from, d.window_to) }) : "";
});
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.savings") }}</h1>
    <ProductTabs />
    <div class="flex flex-wrap items-center justify-between gap-sm">
      <ScopeSwitcher />
      <p v-if="catalogueStatus" class="text-[13px] text-muted" data-test="catalogue-status">{{ catalogueStatus }}</p>
    </div>

    <Panel :title="t('savings.alternativesTitle')">
      <template #actions>
        <div class="segmented" role="group" :aria-label="t('savings.viewLabel')">
          <button
            v-for="v in VIEWS"
            :key="v"
            type="button"
            class="segment"
            :data-test="`view-${v}`"
            :aria-pressed="view === v"
            @click="setQuery({ view: v })"
          >
            {{ t(`savings.views.${v}`) }}
          </button>
        </div>
      </template>
      <div class="mb-md flex flex-wrap items-center justify-between gap-sm">
        <p class="text-muted">{{ t(`savings.intro.${view}`) }}</p>
        <label v-if="view === 'healthier'" class="flex items-center gap-sm text-[13px] text-muted">
          {{ t("savings.toleranceLabel") }}
          <select
            class="field text-[15px] text-fg"
            data-test="tolerance"
            :value="tolerance"
            @change="setQuery({ tolerance: ($event.target as HTMLSelectElement).value })"
          >
            <option v-for="v in TOLERANCES" :key="v" :value="v">
              {{ v === 0 ? t("savings.toleranceNone") : t("savings.tolerance", { pct: Math.round(v * 100) }) }}
            </option>
          </select>
        </label>
      </div>

      <p v-if="view === 'cheaper' && yearlySaving > 0" class="mb-md font-medium" data-test="alt-headline">
        {{ t("savings.headline", { amount: formatWholeEuro(yearlySaving) }) }}
      </p>
      <p class="sr-only" role="status" aria-live="polite" data-test="live-region">{{ announcement }}</p>
      <Banner v-if="changeFailed" tone="warning" class="mb-md">{{ t("savings.hideError") }}</Banner>

      <Banner v-if="list.error.value" tone="warning">{{ t("savings.loadError") }}</Banner>
      <template v-else-if="list.data.value">
        <EmptyState v-if="items.length === 0" bare :title="t(`savings.empty.${view}`)" :body="t('savings.emptyBody')" />
        <template v-else>
          <ul :class="{ 'opacity-50': list.loading.value }" data-test="alternatives">
            <li v-for="item in items" :key="item.product.webshop_id" data-test="alt-item" class="border-b border-line py-md first:pt-0 last:border-b-0">
              <ProductLine
                :product="item.product"
                :to="ownLink(item.product)"
                :details="itemDetails(item)"
                :show-score="view === 'healthier'"
              />
              <ul
                class="mt-sm flex flex-col gap-sm border-l-2 border-line pl-md md:ml-[52px]"
                :aria-label="t('savings.alternativesFor', { title: item.product.title })"
              >
                <li v-for="alt in item.alternatives" :key="alt.product.webshop_id" data-test="alternative">
                  <p
                    v-if="justHidden.has(pairKey(item, alt))"
                    class="flex flex-wrap items-center gap-x-sm py-xs text-[13px] text-muted"
                    data-test="hidden-undo"
                  >
                    {{ t("savings.hiddenOne", { title: alt.product.title }) }}
                    <button
                      type="button"
                      class="font-medium text-accent underline hover:brightness-90"
                      data-test="undo"
                      :disabled="changing"
                      @click="undo(item, alt)"
                    >
                      {{ t("savings.undo") }}
                    </button>
                  </p>
                  <div v-else class="flex items-center gap-sm">
                    <ProductLine
                      class="flex-1"
                      small
                      :show-score="view === 'healthier'"
                      :product="alt.product"
                      :to="ownLink(alt.product)"
                      :known="alt.known"
                      :elsewhere="alt.in_store === false"
                      :details="altLine(item, alt)"
                      :value="altValue(alt)"
                      good
                    />
                    <button
                      type="button"
                      class="flex size-11 shrink-0 items-center justify-center rounded-full text-[22px] leading-none text-muted hover:bg-surface hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:opacity-50"
                      :title="t('savings.hide')"
                      :aria-label="`${t('savings.hide')}: ${alt.product.title}`"
                      :disabled="changing"
                      data-test="hide"
                      @click="hide(item, alt)"
                    >
                      <span aria-hidden="true">×</span>
                    </button>
                  </div>
                </li>
                <li v-if="item.alternatives.length === 0" class="text-[13px] text-muted" data-test="none-of-kind">
                  {{ item.similar_pending ? t("savings.noneOfKindPending") : t(`savings.noneOfKind.${view}`) }}
                </li>
              </ul>
              <details v-if="item.others_total > 0" class="mt-sm md:ml-[52px]" data-test="alt-others">
                <summary class="cursor-pointer text-[13px] font-medium text-muted hover:text-fg">{{ othersLabel(item) }}</summary>
                <ul class="mt-sm flex flex-col gap-sm border-l-2 border-line pl-md">
                  <li v-for="alt in item.others" :key="alt.product.webshop_id" data-test="other">
                    <ProductLine
                      small
                      :show-score="view === 'healthier'"
                      :product="alt.product"
                      :to="ownLink(alt.product)"
                      :known="alt.known"
                      :elsewhere="alt.in_store === false"
                      :details="altLine(item, alt)"
                      :value="altValue(alt)"
                      good
                    />
                  </li>
                </ul>
                <p v-if="item.others_total > item.others.length" class="mt-xs pl-md text-[13px] text-muted">
                  {{ t("savings.othersMore", { n: item.others.length }) }}
                </p>
              </details>
            </li>
          </ul>
          <div v-if="items.length < list.data.value.total" class="mt-md text-center">
            <AppButton data-test="alt-more" :disabled="loadingMore" @click="showMore">{{ t("products.more") }}</AppButton>
          </div>
          <p class="mt-md text-[13px] text-muted" data-test="alt-window">{{ windowText }}</p>
        </template>
      </template>
      <div class="mt-sm">
        <HiddenSuggestions :items="hidden.data.value ?? []" :busy="changing" @show="showAgain" />
      </div>
    </Panel>

    <BasketNowPanel :scope="scope" />
  </div>
</template>
