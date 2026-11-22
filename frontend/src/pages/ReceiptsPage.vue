<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter, type LocationQuery, type LocationQueryValue } from "vue-router";
import { getReceipts, getStores, getTags } from "../api/endpoints";
import type { ReceiptQuery, ReceiptSort } from "../api/types";
import Banner from "../components/Banner.vue";
import ColumnLabels from "../components/ColumnLabels.vue";
import EmptyState from "../components/EmptyState.vue";
import ExportLink from "../components/ExportLink.vue";
import ListRow from "../components/ListRow.vue";
import Panel from "../components/Panel.vue";
import PeriodPicker from "../components/PeriodPicker.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import TagChip from "../components/TagChip.vue";
import TextInput from "../components/TextInput.vue";
import { useAsync } from "../composables/useAsync";
import { useHousehold } from "../composables/useHousehold";
import { useScope } from "../composables/useScope";
import { useToday } from "../composables/useToday";
import { formatDayTime, formatEuro } from "../lib/format";

/** The sort choices: a column and a direction, each with its own label. */
const SORTS: { sort: ReceiptSort; order: "asc" | "desc"; key: string }[] = [
  { sort: "date", order: "desc", key: "dateDesc" },
  { sort: "date", order: "asc", key: "dateAsc" },
  { sort: "total", order: "desc", key: "totalDesc" },
  { sort: "total", order: "asc", key: "totalAsc" },
  { sort: "items", order: "desc", key: "itemsDesc" },
  { sort: "items", order: "asc", key: "itemsAsc" },
  { sort: "store", order: "asc", key: "storeAsc" },
  { sort: "store", order: "desc", key: "storeDesc" },
];
/** The query keys of the sort and filters; the period and scope keys are not among them. */
const FILTER_KEYS = ["sort", "order", "min_total", "max_total", "min_items", "max_items", "store", "tag", "excluded"] as const;
/**
 * Which receipts to show, by the URL's `excluded` value: all (no value), only the counted
 * ones ("counted"), or only those excluded from statistics ("only").
 */
const SHOW_CHOICES = ["include", "counted", "only"] as const;
type ShowChoice = (typeof SHOW_CHOICES)[number];

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const today = useToday();
const { scope, period, periodKey, resetOnNotFound } = useScope();
const { isHousehold, memberNames } = useHousehold(scope);

function first(value: LocationQueryValue | LocationQueryValue[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v ?? null;
}

/** A number from the URL: euros may use a comma, with dots between thousands; null when missing or not a number. */
function numberAt(key: string): number | null {
  const typed = first(route.query[key])?.trim();
  const raw = typed?.includes(",") ? typed.replace(/\./g, "").replace(",", ".") : typed;
  if (!raw) return null;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

// ---- sort and filters, kept in the URL ----

const sortChoice = computed(() => {
  const sort = first(route.query.sort);
  const order = first(route.query.order);
  return SORTS.find((s) => s.sort === sort && s.order === order) ?? SORTS.find((s) => s.sort === sort) ?? SORTS[0];
});
/** All values of a query key that may repeat. */
function listAt(key: string): string[] {
  const v = route.query[key];
  return (Array.isArray(v) ? v : v ? [v] : []).filter((s): s is string => !!s);
}
const stores = computed(() => listAt("store"));
const tags = computed(() => listAt("tag"));
const show = computed<ShowChoice>(() => {
  const v = first(route.query.excluded);
  return v === "counted" || v === "only" ? v : "include";
});
const totals = computed(() => [numberAt("min_total"), numberAt("max_total")] as const);
const itemCounts = computed(() => {
  const whole = (n: number | null) => (n === null ? null : Math.floor(n));
  return [whole(numberAt("min_items")), whole(numberAt("max_items"))] as const;
});
/** A pair whose minimum is above its maximum is not used. */
const reversed = (pair: readonly [number | null, number | null]) =>
  pair[0] !== null && pair[1] !== null && pair[0] > pair[1];
const badRange = computed(() => reversed(totals.value) || reversed(itemCounts.value));

const query = computed<ReceiptQuery>(() => {
  const q: ReceiptQuery = { sort: sortChoice.value.sort, order: sortChoice.value.order };
  if (!reversed(totals.value)) {
    const [min, max] = totals.value;
    if (min !== null) q.min_total = Math.round(min * 100);
    if (max !== null) q.max_total = Math.round(max * 100);
  }
  if (!reversed(itemCounts.value)) {
    const [min, max] = itemCounts.value;
    if (min !== null) q.min_items = min;
    if (max !== null) q.max_items = max;
  }
  if (stores.value.length) q.store = stores.value;
  if (tags.value.length) q.tag = tags.value;
  if (show.value !== "counted") q.excluded = show.value;
  return q;
});
const queryKey = computed(() => JSON.stringify(query.value));
const filtered = computed(() => FILTER_KEYS.some((key) => route.query[key] !== undefined));
/** Whether a filter, not only a sort, can be why the list is empty. */
const narrowed = computed(() =>
  FILTER_KEYS.some((key) => key !== "sort" && key !== "order" && route.query[key] !== undefined),
);

function setFilters(patch: Record<string, string | string[] | null>) {
  const next: LocationQuery = { ...route.query };
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === "" || (Array.isArray(value) && value.length === 0)) delete next[key];
    else next[key] = value;
  }
  return router.replace({ query: next });
}

function resetFilters() {
  const next: LocationQuery = { ...route.query };
  for (const key of FILTER_KEYS) delete next[key];
  return router.replace({ query: next });
}

function chooseSort(key: string) {
  const choice = SORTS.find((s) => s.key === key) ?? SORTS[0];
  return choice === SORTS[0] ? setFilters({ sort: null, order: null }) : setFilters({ sort: choice.sort, order: choice.order });
}

/** The text fields, which write to the URL when they lose focus or Enter is pressed. */
const fields = ref({ min_total: "", max_total: "", min_items: "", max_items: "" });
watch(
  () => route.query,
  (q) => {
    for (const key of Object.keys(fields.value) as (keyof typeof fields.value)[]) fields.value[key] = first(q[key]) ?? "";
  },
  { immediate: true },
);
const applyField = (key: keyof typeof fields.value) => setFilters({ [key]: fields.value[key].trim() });

function toggleStore(name: string, on: boolean) {
  const next = on ? [...stores.value, name] : stores.value.filter((s) => s !== name);
  return setFilters({ store: next });
}

function toggleTag(name: string, on: boolean) {
  const next = on ? [...tags.value, name] : tags.value.filter((s) => s !== name);
  return setFilters({ tag: next });
}

const chooseShow = (choice: string) => setFilters({ excluded: choice === "include" ? null : choice });

// ---- data ----

const storeList = useAsync(() => getStores(scope.value), [scope], true);
const tagList = useAsync(() => getTags(scope.value), [scope], true);
/** The scope's tags, with any chosen tag that no receipt has any more, so it can be unticked. */
const tagOptions = computed(() => {
  const known = (tagList.data.value ?? []).map((x) => x.tag);
  const lower = new Set(known.map((x) => x.toLowerCase()));
  return [...known, ...tags.value.filter((x) => !lower.has(x.toLowerCase()))];
});
const receipts = useAsync(
  () => getReceipts(scope.value, period.value.start, period.value.end, query.value),
  [scope, periodKey, queryKey],
  true,
);
resetOnNotFound(receipts.error);

/** In the order the API gives. */
const rows = computed(() =>
  (receipts.data.value ?? []).map((r) => {
    const parts = [formatDayTime(r.purchased_at, today.value), t("receipts.items", { n: r.line_count }, r.line_count)];
    if (isHousehold.value) parts.push(memberNames.value.get(r.user_id) ?? t("overview.formerMember"));
    return {
      id: r.id,
      label: r.store ?? "—",
      sublabel: parts.join(" · "),
      value: formatEuro(r.total_cents),
      to: { path: `/receipts/${r.id}`, query: route.query },
      tags: r.tags,
      excluded: r.excluded,
    };
  }),
);

const storesLabel = computed(() =>
  stores.value.length ? t("receipts.storesChosen", { n: stores.value.length }, stores.value.length) : t("receipts.allStores"),
);
const tagsLabel = computed(() => (tags.value.length ? tags.value.join(", ") : t("receipts.allTags")));
const fieldClass = "w-[6rem]";
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.receipts") }}</h1>
    <div class="flex flex-wrap items-center gap-md">
      <ScopeSwitcher />
      <PeriodPicker class="md:ml-auto" />
    </div>

    <Panel data-test="receipt-filters" :title="t('receipts.filters')">
      <div class="flex flex-wrap items-end gap-md">
        <label class="flex flex-col gap-xs text-[13px] text-muted">
          {{ t("receipts.sortLabel") }}
          <select
            data-test="receipt-sort"
            :value="sortChoice.key"
            class="field"
            @change="chooseSort(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="s in SORTS" :key="s.key" :value="s.key">{{ t(`receipts.sort.${s.key}`) }}</option>
          </select>
        </label>

        <fieldset class="flex flex-col gap-xs">
          <legend class="mb-xs text-[13px] text-muted">{{ t("receipts.total") }}</legend>
          <div class="flex items-center gap-xs">
            <TextInput
              v-model="fields.min_total"
              data-test="min-total"
              :class="fieldClass"
              inputmode="decimal"
              :placeholder="t('receipts.min')"
              :aria-label="t('receipts.minTotal')"
              @change="applyField('min_total')"
            />
            <span aria-hidden="true">–</span>
            <TextInput
              v-model="fields.max_total"
              data-test="max-total"
              :class="fieldClass"
              inputmode="decimal"
              :placeholder="t('receipts.max')"
              :aria-label="t('receipts.maxTotal')"
              @change="applyField('max_total')"
            />
          </div>
        </fieldset>

        <fieldset class="flex flex-col gap-xs">
          <legend class="mb-xs text-[13px] text-muted">{{ t("receipts.itemCount") }}</legend>
          <div class="flex items-center gap-xs">
            <TextInput
              v-model="fields.min_items"
              data-test="min-items"
              :class="fieldClass"
              type="number"
              min="0"
              :placeholder="t('receipts.min')"
              :aria-label="t('receipts.minItems')"
              @change="applyField('min_items')"
            />
            <span aria-hidden="true">–</span>
            <TextInput
              v-model="fields.max_items"
              data-test="max-items"
              :class="fieldClass"
              type="number"
              min="0"
              :placeholder="t('receipts.max')"
              :aria-label="t('receipts.maxItems')"
              @change="applyField('max_items')"
            />
          </div>
        </fieldset>

        <details data-test="store-filter" class="relative">
          <summary class="field cursor-pointer select-none">
            <span class="text-[13px] text-muted">{{ t("receipts.stores") }}:</span> {{ storesLabel }}
          </summary>
          <div class="mt-xs flex max-h-[16rem] flex-col gap-xs overflow-y-auto rounded-base border border-line bg-raised p-sm">
            <label v-for="name in storeList.data.value ?? []" :key="name" class="flex items-center gap-sm">
              <input
                type="checkbox"
                data-test="store-option"
                :value="name"
                :checked="stores.includes(name)"
                @change="toggleStore(name, ($event.target as HTMLInputElement).checked)"
              />
              {{ name }}
            </label>
          </div>
        </details>

        <details data-test="tag-filter" class="relative">
          <summary class="field cursor-pointer select-none">
            <span class="text-[13px] text-muted">{{ t("receipts.tags") }}:</span> {{ tagsLabel }}
          </summary>
          <div class="mt-xs flex max-h-[16rem] flex-col gap-xs overflow-y-auto rounded-base border border-line bg-raised p-sm">
            <p v-if="tagOptions.length === 0" class="text-[13px] text-muted">{{ t("receipts.noTags") }}</p>
            <label v-for="name in tagOptions" :key="name" class="flex items-center gap-sm">
              <input
                type="checkbox"
                data-test="tag-option"
                :value="name"
                :checked="tags.includes(name)"
                @change="toggleTag(name, ($event.target as HTMLInputElement).checked)"
              />
              {{ name }}
            </label>
          </div>
        </details>

        <label class="flex flex-col gap-xs text-[13px] text-muted">
          {{ t("receipts.show") }}
          <select
            data-test="receipt-show"
            :value="show"
            class="field"
            @change="chooseShow(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="c in SHOW_CHOICES" :key="c" :value="c">{{ t(`receipts.showChoice.${c}`) }}</option>
          </select>
        </label>

        <button
          v-if="filtered"
          type="button"
          data-test="reset-filters"
          class="py-sm text-[13px] font-semibold text-accent hover:underline"
          @click="resetFilters"
        >
          {{ t("receipts.reset") }}
        </button>
      </div>
      <p v-if="badRange" data-test="bad-range" class="mt-sm text-sm text-warn">{{ t("receipts.badRange") }}</p>
    </Panel>

    <Banner v-if="receipts.error.value" tone="warning">{{ t("receipts.loadError") }}</Banner>

    <template v-else-if="receipts.data.value">
      <EmptyState v-if="rows.length === 0 && narrowed" :title="t('receipts.noMatch')" />
      <EmptyState
        v-else-if="rows.length === 0"
        :title="t('receipts.empty.title')"
        :body="t('receipts.empty.body')"
      />
      <Panel v-else :title="t('receipts.title')">
        <ColumnLabels :left="t('columns.receipt')" :right="t('columns.total')" />
        <ListRow
          v-for="row in rows"
          :key="row.id"
          data-test="receipt"
          :label="row.label"
          :sublabel="row.sublabel"
          :value="row.value"
          :to="row.to"
        >
          <template v-if="row.excluded || row.tags.length">
            <TagChip v-if="row.excluded" data-test="excluded-chip" tone="warn">{{ t("receipts.excluded") }}</TagChip>
            <TagChip v-for="tag in row.tags" :key="tag" data-test="tag-chip">{{ tag }}</TagChip>
          </template>
        </ListRow>
      </Panel>

      <ExportLink :scope="scope" :from="period.start" :to="period.end" />
    </template>
  </div>
</template>
