<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter, type RouteLocationRaw } from "vue-router";
import { DialogContent, DialogDescription, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from "reka-ui";
import { getCatalogueProducts, getGroups, getProducts, getReceipts, getTaxonomy } from "../api/endpoints";
import type { CatalogueRow, Group, ProductRow, Receipt, TaxonomyNode } from "../api/types";
import { useScope } from "../composables/useScope";
import { dataVersion } from "../composables/useSyncWatch";
import { formatDay, formatEuro } from "../lib/format";
import { todayAmsterdam } from "../lib/periods";
import {
  DEBOUNCE_MS,
  GROUP_LIMIT,
  matchesWords,
  rememberSearch,
  searchNamed,
  searchReceipts,
} from "../lib/search";

/**
 * A search dialog: one box that finds products, receipts, categories, pages and
 * actions. Arrow keys move through the results, Enter opens one and Escape
 * closes the dialog. On a phone it fills the screen.
 *
 * Products come from the products endpoint, which searches title, brand and
 * receipt text. A group "All of AH" adds products of AH's whole range that are not
 * among them, and a last entry opens the Products page on all of AH. Receipts, categories and groups are loaded once when the dialog
 * opens and filtered here. It emits `sync` for the Sync now action.
 */
const props = defineProps<{ pages: { key: string; label: string; to: RouteLocationRaw }[] }>();
const emit = defineEmits<{ sync: [] }>();
const open = defineModel<boolean>("open", { required: true });

const RECENT_KEY = "bonnetje:recent-searches";
const LISTBOX_ID = "search-listbox";

type GroupKey = "recent" | "pages" | "products" | "catalogue" | "receipts" | "categories";

interface Item {
  id: string;
  label: string;
  hint?: string;
  image?: string | null;
  run: () => void;
}

const { t } = useI18n();
const router = useRouter();
const { scope } = useScope();

const query = ref("");
const active = ref(0);
const products = ref<ProductRow[]>([]);
const catalogue = ref<CatalogueRow[]>([]);
const productsLoading = ref(false);
const loadFailed = ref(false);
const receipts = ref<Receipt[]>([]);
const taxonomy = ref<TaxonomyNode[]>([]);
const groups = ref<Group[]>([]);
const recent = ref<string[]>([]);
const listEl = ref<HTMLElement | null>(null);

function readRecent(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

function writeRecent(list: string[]) {
  recent.value = list;
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(list));
  } catch {
    // Without storage the searches are only kept until the page closes.
  }
}

// ---- loading ----

let loadedReceipts = "";
let loadedStatic = false;

/** Load what is filtered here; again for another household or after new receipts arrived. */
async function loadLocal() {
  const key = `${scope.value}:${dataVersion.value}`;
  const jobs: Promise<unknown>[] = [];
  if (key !== loadedReceipts) {
    loadedReceipts = key;
    jobs.push(
      getReceipts(scope.value, "2000-01-01", todayAmsterdam(), { excluded: "include" }).then(
        (list) => (receipts.value = list),
        () => (loadFailed.value = true),
      ),
    );
  }
  if (!loadedStatic) {
    loadedStatic = true;
    jobs.push(
      getTaxonomy().then(
        (list) => (taxonomy.value = list),
        () => ((loadFailed.value = true), (loadedStatic = false)),
      ),
      getGroups().then(
        (list) => (groups.value = list),
        () => ((loadFailed.value = true), (loadedStatic = false)),
      ),
    );
  }
  await Promise.all(jobs);
}

let timer: ReturnType<typeof setTimeout> | undefined;
let latest = 0;

async function loadProducts(q: string) {
  const id = ++latest;
  productsLoading.value = true;
  try {
    // Room for the products that are already in the products group.
    const [found, range] = await Promise.all([
      getProducts(scope.value, { q, limit: GROUP_LIMIT }),
      getCatalogueProducts(scope.value, { q, limit: GROUP_LIMIT * 2 }).catch(() => null),
    ]);
    if (id === latest) {
      products.value = found.items;
      catalogue.value = range?.items ?? [];
      if (range === null) loadFailed.value = true;
    }
  } catch {
    if (id === latest) {
      products.value = [];
      catalogue.value = [];
      loadFailed.value = true;
    }
  } finally {
    if (id === latest) productsLoading.value = false;
  }
}

watch(query, (value) => {
  clearTimeout(timer);
  active.value = 0;
  const q = value.trim();
  if (!q) {
    latest += 1;
    products.value = [];
    catalogue.value = [];
    productsLoading.value = false;
    return;
  }
  productsLoading.value = true;
  timer = setTimeout(() => void loadProducts(q), DEBOUNCE_MS);
});
onBeforeUnmount(() => clearTimeout(timer));

watch(open, (isOpen) => {
  if (!isOpen) return;
  query.value = "";
  active.value = 0;
  loadFailed.value = false;
  recent.value = readRecent();
  void loadLocal();
});

// ---- results ----

const q = computed(() => query.value.trim());

const productLink = (p: ProductRow): RouteLocationRaw =>
  p.webshop_id !== null
    ? { path: `/products/${p.webshop_id}`, query: { scope: scope.value } }
    : { path: "/products", query: { scope: scope.value, q: p.name } };

const groupItems = computed(() => {
  const go = (to: RouteLocationRaw) => () => void router.push(to);
  const word = q.value;
  const result: { key: GroupKey; items: Item[] }[] = [];

  if (!word) {
    result.push({
      key: "recent",
      items: recent.value.map((r) => ({ id: `recent:${r}`, label: r, run: () => (query.value = r) })),
    });
  }

  const pages: Item[] = props.pages.map((p) => ({ id: `page:${p.key}`, label: p.label, run: go(p.to) }));
  pages.push({ id: "action:sync", label: t("search.syncNow"), hint: t("search.syncHint"), run: () => emit("sync") });
  result.push({ key: "pages", items: word ? pages.filter((p) => matchesWords(p.label, word)) : pages });

  if (word) {
    result.push({
      key: "products",
      items: products.value.map((p) => ({
        id: `product:${p.webshop_id ?? `h${p.hq_id}`}`,
        label: p.title ?? p.name,
        hint: [
          p.brand,
          formatEuro(p.spent_cents),
          p.excluded_times > 0 ? t("products.excludedTimes", { n: p.excluded_times }, p.excluded_times) : null,
        ]
          .filter(Boolean)
          .join(" · "),
        image: p.image_url,
        run: go(productLink(p)),
      })),
    });
    const listed = new Set(products.value.map((p) => p.webshop_id));
    const range: Item[] = catalogue.value
      .filter((c) => !listed.has(c.webshop_id))
      .slice(0, GROUP_LIMIT)
      .map((c) => ({
        id: `catalogue:${c.webshop_id}`,
        label: c.title,
        hint: [
          c.brand,
          c.unit_price_cents !== null && c.unit_price_unit !== null
            ? t(`finding.per.${c.unit_price_unit}`, { amount: formatEuro(c.unit_price_cents) })
            : c.shelf_cents !== null
              ? formatEuro(c.shelf_cents)
              : null,
          c.times_bought > 0 ? t("products.boughtTimes", { n: c.times_bought }, c.times_bought) : null,
        ]
          .filter(Boolean)
          .join(" · "),
        image: c.image_url,
        run: go({ path: `/products/${c.webshop_id}`, query: { scope: scope.value } }),
      }));
    if (range.length > 0) {
      range.push({
        id: "catalogue:more",
        label: t("search.moreCatalogue", { query: word }),
        run: go({ path: "/products", query: { scope: scope.value, source: "all", q: word } }),
      });
    }
    result.push({ key: "catalogue", items: range });
    result.push({
      key: "receipts",
      items: searchReceipts(receipts.value, word).map((r) => ({
        id: `receipt:${r.id}`,
        label: [formatDay(r.purchased_at), r.store].filter(Boolean).join(" · "),
        hint: [formatEuro(r.total_cents), t("search.items", { n: r.line_count }), r.excluded ? t("receipts.excluded") : null]
          .filter(Boolean)
          .join(" · "),
        run: go({ path: `/receipts/${r.id}`, query: { scope: scope.value } }),
      })),
    });
    const names = new Map(taxonomy.value.map((n) => [n.id, n.name]));
    const categories: Item[] = [
      ...searchNamed(groups.value, word).map((g) => ({
        id: `group:${g.id}`,
        label: g.name,
        hint: t("search.ownGroup"),
        run: go({ path: "/products", query: { scope: scope.value, group: `group:${g.id}` } }),
      })),
      ...searchNamed(taxonomy.value, word).map((n) => ({
        id: `taxonomy:${n.id}`,
        label: n.name,
        hint: (n.parent_id !== null && names.get(n.parent_id)) || t("search.category"),
        run: go({ path: "/products", query: { scope: scope.value, taxonomy: String(n.id) } }),
      })),
    ];
    result.push({ key: "categories", items: categories.slice(0, GROUP_LIMIT) });
  }
  return result.filter((g) => g.items.length > 0);
});

const flat = computed(() => groupItems.value.flatMap((g) => g.items));
const activeItem = computed(() => flat.value[Math.min(active.value, flat.value.length - 1)] ?? null);
const activeId = computed(() => (activeItem.value ? optionId(activeItem.value) : undefined));
const optionId = (item: Item) => `search-option-${item.id}`;
const groupLabelId = (key: GroupKey) => `search-group-${key}`;
const groupTitle = (key: GroupKey) => (key === "recent" ? t("search.recent") : t(`search.groups.${key}`));

const status = computed(() => {
  if (!q.value) return "";
  if (productsLoading.value) return t("search.loading");
  return flat.value.length === 0 ? t("search.empty", { query: q.value }) : t("search.found", { n: flat.value.length });
});
const showEmpty = computed(() => q.value !== "" && !productsLoading.value && flat.value.length === 0);

watch(flat, () => {
  if (active.value >= flat.value.length) active.value = 0;
});

watch(activeId, async (id) => {
  await nextTick();
  if (id) listEl.value?.querySelector(`[id="${id}"]`)?.scrollIntoView?.({ block: "nearest" });
});

function move(delta: number) {
  const n = flat.value.length;
  if (n > 0) active.value = (active.value + delta + n) % n;
}

function choose(item: Item) {
  if (item.id.startsWith("recent:")) {
    item.run();
    return;
  }
  if (q.value) writeRecent(rememberSearch(readRecent(), q.value));
  open.value = false;
  item.run();
}

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing) return;
  if (event.key === "ArrowDown") move(1);
  else if (event.key === "ArrowUp") move(-1);
  else if (event.key === "Enter") {
    if (activeItem.value) choose(activeItem.value);
  } else return;
  event.preventDefault();
}

/** Where each item sits in the flat list, for the pointer. */
const indexOf = (item: Item) => flat.value.indexOf(item);
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-40 bg-black/40" />
      <DialogContent
        data-test="search-dialog"
        class="fixed inset-0 z-50 flex h-dvh flex-col bg-raised pt-[env(safe-area-inset-top)] text-fg md:inset-auto md:left-1/2 md:top-[12vh] md:h-auto md:max-h-[70vh] md:w-[38rem] md:max-w-[calc(100vw-2rem)] md:-translate-x-1/2 md:rounded-card md:shadow-[var(--shadow-card),0_8px_24px_rgba(0,0,0,0.18)]"
      >
        <DialogTitle class="sr-only">{{ t("search.title") }}</DialogTitle>
        <DialogDescription class="sr-only">{{ t("search.description") }}</DialogDescription>
        <div class="flex items-center gap-sm border-b border-line px-lg py-md">
          <svg class="size-[18px] shrink-0 text-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            v-model="query"
            data-test="search-input"
            type="search"
            role="combobox"
            autocomplete="off"
            autocapitalize="off"
            spellcheck="false"
            enterkeyhint="go"
            aria-autocomplete="list"
            aria-expanded="true"
            :aria-controls="LISTBOX_ID"
            :aria-activedescendant="activeId"
            :aria-label="t('search.title')"
            :placeholder="t('search.placeholder')"
            class="min-w-0 flex-1 appearance-none bg-transparent py-xs text-[16px] outline-none placeholder:text-muted"
            @keydown="onKeydown"
          />
          <button
            type="button"
            data-test="search-close"
            class="shrink-0 rounded-base px-sm py-xs font-medium text-muted hover:text-fg"
            :aria-label="t('search.close')"
            @click="open = false"
          >
            <span aria-hidden="true">Esc</span>
          </button>
        </div>

        <div class="sr-only" role="status" aria-live="polite">{{ status }}</div>

        <div
          :id="LISTBOX_ID"
          ref="listEl"
          role="listbox"
          :aria-label="t('search.results')"
          class="min-h-0 flex-1 overflow-y-auto overscroll-contain px-sm py-sm pb-[calc(0.5rem+env(safe-area-inset-bottom))]"
        >
          <p v-if="showEmpty" data-test="search-empty" class="px-md py-lg text-muted" aria-hidden="true">
            {{ t("search.empty", { query: q }) }}
          </p>
          <p v-else-if="loadFailed && q" class="px-md py-sm text-[13px] text-muted">{{ t("search.loadError") }}</p>
          <div
            v-for="group in groupItems"
            :key="group.key"
            role="group"
            :aria-labelledby="groupLabelId(group.key)"
            :data-test="`search-group-${group.key}`"
            class="pb-sm"
          >
            <div class="flex items-center justify-between px-md py-xs">
              <div :id="groupLabelId(group.key)" class="text-[12px] font-semibold uppercase tracking-wide text-muted">
                {{ groupTitle(group.key) }}
              </div>
              <button
                v-if="group.key === 'recent'"
                type="button"
                data-test="search-clear-recent"
                class="text-[12px] text-muted hover:text-fg hover:underline"
                @click="writeRecent([])"
              >
                {{ t("search.clearRecent") }}
              </button>
            </div>
            <div
              v-for="item in group.items"
              :id="optionId(item)"
              :key="item.id"
              role="option"
              data-test="search-option"
              :aria-selected="indexOf(item) === active"
              class="flex cursor-pointer items-center gap-md rounded-base px-md py-sm"
              :class="indexOf(item) === active ? 'bg-accent-soft text-accent-strong' : ''"
              @mousemove="active = indexOf(item)"
              @click="choose(item)"
            >
              <img
                v-if="item.image"
                :src="item.image"
                alt=""
                loading="lazy"
                class="size-8 shrink-0 rounded-base bg-white object-contain p-[2px]"
              />
              <span class="min-w-0 flex-1 truncate">{{ item.label }}</span>
              <span v-if="item.hint" class="max-w-[50%] shrink-0 truncate text-[13px] text-muted">{{ item.hint }}</span>
            </div>
          </div>
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
