<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter, type LocationQueryValue, type RouteLocationRaw } from "vue-router";
import { getCatalogueProducts, getGroups, getMyStore, getProducts, getTaxonomy } from "../api/endpoints";
import type { CatalogueRow, CatalogueSort, ProductRow, ProductSort, TaxonomyNode } from "../api/types";
import AppButton from "../components/AppButton.vue";
import Banner from "../components/Banner.vue";
import EmptyState from "../components/EmptyState.vue";
import EstimatedBadge from "../components/EstimatedBadge.vue";
import Panel from "../components/Panel.vue";
import ProductTabs from "../components/ProductTabs.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import TextInput from "../components/TextInput.vue";
import { useAsync } from "../composables/useAsync";
import { householdIdOf, useScope } from "../composables/useScope";
import { formatDay, formatEuro, formatPeriod } from "../lib/format";
import { parseRange } from "../lib/periods";
import { storeAddress } from "../lib/stores";

const PAGE_SIZE = 50;
const SEARCH_DELAY_MS = 300;
const SORTS: ProductSort[] = ["spent", "times", "last", "name"];
const CATALOGUE_SORTS: CatalogueSort[] = ["name", "price"];

/** A row of the list: a product the scope bought, or one of AH's whole range. */
type Row = { kind: "bought"; p: ProductRow } | { kind: "catalogue"; c: CatalogueRow };

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { scope, resetOnNotFound } = useScope();

function first(value: LocationQueryValue | LocationQueryValue[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v ?? null;
}

// ---- the filters, kept in the URL ----

const q = computed(() => first(route.query.q) ?? "");
const taxonomyId = computed(() => {
  const n = Number(first(route.query.taxonomy));
  return Number.isInteger(n) && n > 0 ? n : null;
});
const group = computed(() => first(route.query.group));
const range = computed(() => parseRange(first(route.query.from), first(route.query.to)));
/** Whether the list holds what the scope bought or AH's whole range. */
const source = computed<"bought" | "all">(() => (first(route.query.source) === "all" ? "all" : "bought"));
const allOfAh = computed(() => source.value === "all");
const sorts = computed<string[]>(() => (allOfAh.value ? CATALOGUE_SORTS : SORTS));
const sort = computed<string>(() => {
  const v = first(route.query.sort) ?? "";
  return sorts.value.includes(v) ? v : sorts.value[0] === "name" ? "name" : "spent";
});

/** Switch the list; the period and category list only apply to what was bought, and the sorts differ. */
const setSource = (value: "bought" | "all") =>
  setQuery({ source: value === "all" ? "all" : null, sort: null, from: null, to: null, group: null });

/** Set or clear query keys; null removes a key. Typing in the search replaces the history entry. */
function setQuery(patch: Record<string, string | null>, replace = false) {
  const query = { ...route.query };
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === "") delete query[key];
    else query[key] = value;
  }
  return replace ? router.replace({ query }) : router.push({ query });
}

const search = ref(q.value);
watch(q, (value) => {
  if (value !== search.value.trim()) search.value = value;
});
let searchTimer: ReturnType<typeof setTimeout> | undefined;
watch(search, () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(applySearch, SEARCH_DELAY_MS);
});
// A search typed just before leaving must not write q= into the next page.
onBeforeUnmount(() => clearTimeout(searchTimer));
function applySearch() {
  clearTimeout(searchTimer);
  const value = search.value.trim();
  if (value !== q.value) void setQuery({ q: value }, true);
}

// ---- my store ----

const myStore = useAsync(() => getMyStore());
/** The viewer's store; null when they chose none or the instance has it switched off. */
const store = computed(() => (myStore.data.value?.available ? myStore.data.value.store : null));
/** Whether the list shows only what the viewer's store carries; it needs a store. */
const onlyInStore = computed(() => first(route.query.store) === "mine" && store.value !== null);
const toggleInStore = () => setQuery({ store: onlyInStore.value ? null : "mine" });

// ---- data ----

const filterKey = computed(() =>
  JSON.stringify([
    scope.value,
    source.value,
    q.value,
    taxonomyId.value,
    group.value,
    range.value,
    sort.value,
    onlyInStore.value,
  ]),
);

async function load(offset: number): Promise<{ items: Row[]; total: number }> {
  const inStore = onlyInStore.value ? ("true" as const) : undefined;
  if (allOfAh.value) {
    const found = await getCatalogueProducts(scope.value, {
      q: q.value || undefined,
      taxonomy_id: taxonomyId.value ?? undefined,
      sort: sort.value as CatalogueSort,
      limit: PAGE_SIZE,
      offset,
      in_store: inStore,
    });
    return { items: found.items.map((c) => ({ kind: "catalogue" as const, c })), total: found.total };
  }
  const found = await getProducts(scope.value, {
    q: q.value || undefined,
    taxonomy_id: taxonomyId.value ?? undefined,
    group: group.value ?? undefined,
    from: range.value?.start,
    to: range.value?.end,
    sort: sort.value as ProductSort,
    limit: PAGE_SIZE,
    offset,
    in_store: inStore,
  });
  return { items: found.items.map((p) => ({ kind: "bought" as const, p })), total: found.total };
}

const page = useAsync(() => load(0), [filterKey], true);
resetOnNotFound(page.error);
/** Rows of the pages after the first, added by "Show more". */
const more = ref<Row[]>([]);
const loadingMore = ref(false);
watch(filterKey, () => (more.value = []));

const items = computed(() => [...(page.data.value?.items ?? []), ...more.value]);
const total = computed(() => page.data.value?.total ?? 0);

async function showMore() {
  loadingMore.value = true;
  const key = filterKey.value;
  try {
    const next = await load(items.value.length);
    if (key === filterKey.value) more.value = [...more.value, ...next.items];
  } finally {
    loadingMore.value = false;
  }
}

// ---- the category browser ----

const taxonomy = useAsync(() => getTaxonomy());
const groups = useAsync(() => getGroups());
const nodeById = computed(() => new Map((taxonomy.data.value ?? []).map((n) => [n.id, n])));

/** The selected category and its parents, top level first. */
const trail = computed(() => {
  const out: TaxonomyNode[] = [];
  let node = taxonomyId.value === null ? undefined : nodeById.value.get(taxonomyId.value);
  const seen = new Set<number>();
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    out.unshift(node);
    node = node.parent_id === null ? undefined : nodeById.value.get(node.parent_id);
  }
  return out;
});

/** The categories one level below the selected one, A to Z. */
const childNodes = computed(() =>
  (taxonomy.data.value ?? [])
    .filter((n) => {
      const parent = n.parent_id !== null && nodeById.value.has(n.parent_id) ? n.parent_id : null;
      return parent === taxonomyId.value;
    })
    .sort((a, b) => a.name.localeCompare(b.name, "nl")),
);

const openCategory = (id: number | null) => setQuery({ taxonomy: id === null ? null : String(id), group: null });

/** The name of a category list key, as the overview shows it. */
const groupName = computed(() => {
  const key = group.value;
  if (key === null) return null;
  if (key === "unknown") return t("products.unknown");
  if (key.startsWith("group:")) return groups.data.value?.find((g) => `group:${g.id}` === key)?.name ?? "…";
  if (key.startsWith("ah:")) return nodeById.value.get(Number(key.slice(3)))?.name ?? "…";
  return key;
});

// ---- rows ----

const productLink = (p: ProductRow): RouteLocationRaw | null => {
  if (p.webshop_id !== null) return { path: `/products/${p.webshop_id}`, query: { scope: scope.value } };
  if (p.hq_id !== null) return { path: "/categories", query: { fix: String(p.hq_id) } };
  return null;
};

const rowKey = (row: Row) => (row.kind === "catalogue" ? `c:${row.c.webshop_id}` : (row.p.webshop_id ?? `hq:${row.p.hq_id}`));
const rowTitle = (row: Row) => (row.kind === "catalogue" ? row.c.title : (row.p.title ?? row.p.name));
const rowImage = (row: Row) => (row.kind === "catalogue" ? row.c.image_url : row.p.image_url);
const rowLink = (row: Row): RouteLocationRaw | null =>
  row.kind === "catalogue"
    ? { path: `/products/${row.c.webshop_id}`, query: { scope: scope.value } }
    : productLink(row.p);

/** The line under a catalogue product's title: brand, pack, price per unit and how often it was bought. */
function catalogueDetails(c: CatalogueRow): string {
  const parts: string[] = [];
  if (c.brand) parts.push(c.brand);
  if (c.sales_unit_size) parts.push(c.sales_unit_size);
  if (c.unit_price_cents !== null && c.unit_price_unit !== null) {
    parts.push(t(`finding.per.${c.unit_price_unit}`, { amount: formatEuro(c.unit_price_cents) }));
  }
  parts.push(c.times_bought > 0 ? t("products.boughtTimes", { n: c.times_bought }, c.times_bought) : t("products.neverBought"));
  return parts.join(" · ");
}

const rowDetails = (row: Row) => (row.kind === "catalogue" ? catalogueDetails(row.c) : details(row.p));
/** The price on the right: what was spent on a bought product, the shelf price of a catalogue one. */
const rowAmount = (row: Row): string | null =>
  row.kind === "bought" ? formatEuro(row.p.spent_cents) : row.c.shelf_cents === null ? null : formatEuro(row.c.shelf_cents);

function details(p: ProductRow): string {
  const parts: string[] = [];
  if (p.webshop_id === null) parts.push(t("products.unknown"));
  if (p.sales_unit_size) parts.push(p.sales_unit_size);
  parts.push(t("products.times", { n: p.times_bought }, p.times_bought));
  if (p.excluded_times > 0) parts.push(t("products.excludedTimes", { n: p.excluded_times }, p.excluded_times));
  parts.push(t("products.lastBought", { date: formatDay(p.last_bought_at) }));
  if (p.shelf_price_cents !== null) {
    const price = p.weighed ? t("finding.per.kg", { amount: formatEuro(p.shelf_price_cents) }) : formatEuro(p.shelf_price_cents);
    parts.push(t("products.lastPrice", { price }));
  }
  return parts.join(" · ");
}

const chipClass =
  "rounded-full border border-line bg-raised px-md py-xs text-[13px] font-medium hover:border-accent hover:text-accent";
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.products") }}</h1>
    <ProductTabs />

    <div class="flex flex-wrap items-center gap-sm">
      <ScopeSwitcher />
      <form class="flex min-w-0 flex-1 basis-[14rem]" role="search" @submit.prevent="applySearch">
        <TextInput
          v-model="search"
          data-test="product-search"
          class="w-full"
          type="search"
          name="q"
          :aria-label="t('products.search')"
          :placeholder="t('products.search')"
        />
      </form>
      <div role="group" :aria-label="t('products.source.label')" class="flex overflow-hidden rounded-base border border-line text-[13px] font-medium">
        <button
          v-for="option in (['bought', 'all'] as const)"
          :key="option"
          type="button"
          :data-test="`source-${option}`"
          :aria-pressed="source === option"
          class="px-md py-xs"
          :class="source === option ? 'bg-accent-soft text-accent-strong' : 'bg-raised text-muted hover:text-fg'"
          @click="source !== option && setSource(option)"
        >
          {{ option === "all" ? t("products.source.all") : t(householdIdOf(scope) ? "products.source.boughtHousehold" : "products.source.boughtMe") }}
        </button>
      </div>
      <button
        v-if="store"
        type="button"
        data-test="in-my-store"
        :aria-pressed="onlyInStore"
        :title="t('store.filterTitle', { address: storeAddress(store) })"
        class="rounded-base border border-line px-md py-xs text-[13px] font-medium"
        :class="onlyInStore ? 'bg-accent-soft text-accent-strong' : 'bg-raised text-muted hover:text-fg'"
        @click="toggleInStore"
      >
        {{ t("store.filter") }}
      </button>
      <label class="flex items-center gap-sm text-[13px] text-muted">
        {{ t("products.sortLabel") }}
        <select
          data-test="product-sort"
          :value="sort"
          class="field"
          @change="setQuery({ sort: ($event.target as HTMLSelectElement).value })"
        >
          <option v-for="s in sorts" :key="s" :value="s">{{ t(`products.sort.${s}`) }}</option>
        </select>
      </label>
    </div>

    <div v-if="!allOfAh && (range || groupName)" class="flex flex-wrap items-center gap-sm text-[13px]">
      <span v-if="range" data-test="period-filter" class="flex items-center gap-sm rounded-full bg-accent-soft px-md py-xs font-medium text-accent-strong">
        {{ t("products.period", { period: formatPeriod(range) }) }}
        <button type="button" class="font-semibold underline" @click="setQuery({ from: null, to: null })">
          {{ t("products.allTime") }}
        </button>
      </span>
      <span v-if="groupName" data-test="group-filter" class="flex items-center gap-sm rounded-full bg-accent-soft px-md py-xs font-medium text-accent-strong">
        {{ t("products.group", { name: groupName }) }}
        <button
          type="button"
          class="px-xs text-[16px] leading-none"
          :aria-label="t('products.removeFilter')"
          @click="setQuery({ group: null })"
        >
          ×
        </button>
      </span>
    </div>

    <Panel :title="t('products.browse')">
      <nav data-test="category-trail" class="mb-md flex flex-wrap items-center gap-xs text-[13px]">
        <button v-if="trail.length || taxonomyId !== null" type="button" class="font-medium text-accent hover:underline" @click="openCategory(null)">
          {{ t("products.all") }}
        </button>
        <span v-else aria-current="page" class="font-semibold">{{ t("products.all") }}</span>
        <template v-for="(node, i) in trail" :key="node.id">
          <span class="text-muted" aria-hidden="true">›</span>
          <button
            v-if="i < trail.length - 1"
            type="button"
            class="font-medium text-accent hover:underline"
            @click="openCategory(node.id)"
          >
            {{ node.name }}
          </button>
          <span v-else aria-current="page" class="font-semibold">{{ node.name }}</span>
        </template>
      </nav>
      <div class="flex flex-wrap gap-xs">
        <button
          v-for="node in childNodes"
          :key="node.id"
          type="button"
          data-test="category-child"
          :class="chipClass"
          @click="openCategory(node.id)"
        >
          {{ node.name }}
        </button>
        <button
          v-if="!allOfAh && taxonomyId === null && group !== 'unknown'"
          type="button"
          data-test="category-unknown"
          :class="chipClass"
          @click="setQuery({ group: 'unknown' })"
        >
          {{ t("products.unknown") }}
        </button>
      </div>
    </Panel>

    <Banner v-if="page.error.value" tone="warning">{{ t(allOfAh ? "products.catalogueLoadError" : "products.loadError") }}</Banner>
    <template v-else-if="page.data.value">
      <EmptyState v-if="items.length === 0" :title="t(allOfAh ? 'products.catalogueEmpty' : 'products.empty')" />
      <Panel v-else :title="t('products.count', { n: total }, total)" :class="{ 'opacity-50': page.loading.value }">
        <ul>
          <li
            v-for="row in items"
            :key="rowKey(row)"
            data-test="product-row"
            class="border-b border-line py-sm last:border-b-0"
          >
            <component
              :is="rowLink(row) ? 'RouterLink' : 'div'"
              :to="rowLink(row) ?? undefined"
              class="group flex min-w-0 items-center gap-md"
            >
              <img
                v-if="rowImage(row)"
                :src="rowImage(row) ?? undefined"
                alt=""
                loading="lazy"
                class="size-10 shrink-0 rounded-base bg-white object-contain p-[2px]"
              />
              <span v-else class="size-10 shrink-0 rounded-base bg-surface" aria-hidden="true" />
              <span class="min-w-0 flex-1">
                <span class="flex min-w-0 items-center gap-xs">
                  <span class="truncate" :class="{ 'group-hover:text-accent group-hover:underline': rowLink(row) }" :title="rowTitle(row)">{{ rowTitle(row) }}</span>
                  <EstimatedBadge v-if="row.kind === 'bought' && row.p.category_estimated" />
                </span>
                <span class="block truncate text-[13px] text-muted" :title="rowDetails(row)">{{ rowDetails(row) }}</span>
              </span>
              <span v-if="rowAmount(row)" class="shrink-0 font-semibold tabular-nums">{{ rowAmount(row) }}</span>
            </component>
          </li>
        </ul>
        <div v-if="items.length < total" class="mt-md text-center">
          <AppButton data-test="show-more" :disabled="loadingMore" @click="showMore">{{ t("products.more") }}</AppButton>
        </div>
      </Panel>
    </template>
  </div>
</template>
