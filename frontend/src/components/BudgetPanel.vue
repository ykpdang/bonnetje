<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { getBudgetPace, getBudgets, getGroups, getTaxonomy, putBudgets } from "../api/endpoints";
import { ApiError } from "../api/client";
import type { BudgetsUpdate } from "../api/types";
import { useAsync } from "../composables/useAsync";
import { useChange } from "../composables/useChange";
import { householdIdOf } from "../composables/useScope";
import { formatBudget, formatEuro, formatMonth, formatWholeEuro } from "../lib/format";
import { paceText, parseEuros } from "../lib/insights";
import type { Period } from "../lib/periods";
import AppButton from "./AppButton.vue";
import AppDialog from "./AppDialog.vue";
import Banner from "./Banner.vue";
import ColumnLabels from "./ColumnLabels.vue";
import ListRow from "./ListRow.vue";
import Panel from "./Panel.vue";
import TextInput from "./TextInput.vue";

/**
 * A month's spending against the scope's monthly budgets, with where it is
 * heading, and a dialog to change the budgets.
 */
const props = defineProps<{ scope: string; month: Period }>();

const { t } = useI18n();
const { failed, change } = useChange();

const pace = useAsync(() => getBudgetPace(props.scope, props.month.start), [() => props.scope, () => props.month.start], true);
const budgets = useAsync(() => getBudgets(props.scope), [() => props.scope]);

const text = computed(() => (pace.data.value ? paceText(pace.data.value, t) : null));
const canEdit = computed(() => budgets.data.value?.can_edit ?? false);
const hasBudget = computed(() => {
  const b = budgets.data.value;
  return !!b && (b.total_cents !== null || b.categories.length > 0);
});

interface Row {
  key: string;
  label: string;
  value: string;
  sublabel: string;
  share: number;
  over: boolean;
}

/** A row per budget: spent against the budget, and the projection or what is left. */
const rows = computed<Row[]>(() => {
  const p = pace.data.value;
  if (!p) return [];
  const finished = p.method === "complete";
  const row = (key: string, label: string, spent: number, budget: number, projected: number | null): Row => {
    const ahead = finished ? spent : (projected ?? spent);
    const sublabel =
      !finished && projected !== null
        ? t("budget.projected", { amount: formatWholeEuro(projected) })
        : spent > budget
          ? t("budget.over", { amount: formatEuro(spent - budget) })
          : t("budget.left", { amount: formatEuro(budget - spent) });
    return {
      key,
      label,
      value: t("budget.spentOf", { spent: formatEuro(spent), budget: formatBudget(budget) }),
      sublabel,
      share: budget > 0 ? spent / budget : 0,
      over: ahead > budget,
    };
  };
  const out: Row[] = [];
  if (p.budget_cents !== null) out.push(row("total", t("budget.total"), p.spent_cents, p.budget_cents, p.projected_cents));
  for (const c of p.categories) {
    out.push(row(c.key, c.name ?? t("budget.unknownCategory"), c.spent_cents, c.budget_cents, c.projected_cents));
  }
  return out;
});

// ---- editing ----

interface Option {
  key: string;
  name: string;
}

const isHousehold = computed(() => householdIdOf(props.scope) !== null);
const editing = ref(false);
const formTotal = ref("");
const formRows = ref<{ key: string; amount: string }[]>([]);
const formError = ref<string | null>(null);
const options = ref<{ groups: Option[]; ah: Option[] } | null>(null);
/** Keys the API refused on the last save. */
const refused = ref<string[]>([]);

const euros = (cents: number | null) => (cents === null ? "" : String(cents / 100).replace(".", ","));

async function openEditor() {
  const b = budgets.data.value;
  formTotal.value = euros(b?.total_cents ?? null);
  formRows.value = (b?.categories ?? []).map((c) => ({ key: c.key, amount: euros(c.amount_cents) }));
  formError.value = null;
  refused.value = [];
  editing.value = true;
  if (options.value === null) {
    try {
      const [taxonomy, groups] = await Promise.all([getTaxonomy(), isHousehold.value ? Promise.resolve([]) : getGroups()]);
      const byName = (a: Option, b: Option) => a.name.localeCompare(b.name);
      options.value = {
        groups: groups.map((g) => ({ key: `group:${g.id}`, name: g.name })).sort(byName),
        ah: taxonomy.filter((n) => n.parent_id === null).map((n) => ({ key: `ah:${n.id}`, name: n.name })).sort(byName),
      };
    } catch {
      formError.value = t("budget.optionsError");
    }
  }
}

/** A row whose category is in neither list: it was deleted, or never existed. */
function isGone(key: string): boolean {
  if (!key || !options.value) return false;
  return ![...options.value.groups, ...options.value.ah].some((o) => o.key === key);
}

/** A row the API refused although its category is in the lists, such as a group on a household. */
const isRefused = (key: string) => refused.value.includes(key) && !isGone(key);

/** The name of a category in the form, also for one that is no longer in the lists. */
function optionName(key: string): string {
  const all = [...(options.value?.groups ?? []), ...(options.value?.ah ?? [])];
  return all.find((o) => o.key === key)?.name ?? budgets.data.value?.categories.find((c) => c.key === key)?.name ?? key;
}

function addRow() {
  formRows.value = [...formRows.value, { key: "", amount: "" }];
}

function removeRow(index: number) {
  formRows.value = formRows.value.filter((_, i) => i !== index);
}

/** The form as a request body, or null with formError set when it is not valid. */
function formBody(): BudgetsUpdate | null {
  const total = parseEuros(formTotal.value);
  const categories: BudgetsUpdate["categories"] = [];
  let valid = total !== undefined;
  for (const r of formRows.value) {
    if (isGone(r.key)) continue;
    const cents = parseEuros(r.amount);
    if (!r.key && cents === null) continue;
    if (!r.key || cents === null || cents === undefined) valid = false;
    else categories.push({ key: r.key, amount_cents: cents });
  }
  if (!valid) {
    formError.value = t("budget.invalid");
    return null;
  }
  if (new Set(categories.map((c) => c.key)).size !== categories.length) {
    formError.value = t("budget.duplicate");
    return null;
  }
  return { total_cents: total ?? null, categories };
}

async function save() {
  const body = formBody();
  if (!body) return;
  refused.value = [];
  const handle = (e: unknown) => {
    const keys = e instanceof ApiError && e.status === 422 ? e.body.keys : null;
    if (!Array.isArray(keys) || keys.length === 0) return false;
    refused.value = keys.map(String);
    formError.value = t("budget.refused");
    return true;
  };
  if (await change(() => putBudgets(props.scope, body), [budgets.reload, pace.reload], handle)) editing.value = false;
}
</script>

<template>
  <Panel data-test="budget" :title="t('budget.title', { month: formatMonth(month.start) })">
    <template v-if="canEdit" #actions>
      <AppButton data-test="budget-edit" @click="openEditor">
        {{ hasBudget ? t("budget.edit") : t("budget.set") }}
      </AppButton>
    </template>

    <p v-if="pace.error.value" class="text-muted">{{ t("budget.loadError") }}</p>
    <template v-else-if="text">
      <p data-test="budget-headline" class="font-medium">{{ text.headline }}</p>
      <p v-if="text.note" class="mt-xs text-[13px] text-muted">{{ text.note }}</p>
      <div v-if="rows.length" class="mt-md">
        <ColumnLabels :left="t('columns.category')" :right="t('columns.budget')" />
        <ListRow
          v-for="r in rows"
          :key="r.key"
          data-test="budget-row"
          :label="r.label"
          :sublabel="r.sublabel"
          :value="r.value"
          :share="r.share"
          :color="r.over ? 'var(--color-up)' : undefined"
          :tone="r.over ? 'bad' : undefined"
        />
      </div>
      <p v-else-if="budgets.data.value" class="mt-sm text-[13px] text-muted">{{ t("budget.noBudget") }}</p>
      <p v-if="budgets.data.value && !canEdit && hasBudget" class="mt-sm text-[13px] text-muted">
        {{ t("budget.ownersOnly") }}
      </p>
    </template>

    <AppDialog
      v-model:open="editing"
      :title="t('budget.dialogTitle')"
      :description="t('budget.dialogBody')"
      :cancel-label="t('budget.cancel')"
      @submit="save"
    >
      <p v-if="isHousehold" class="text-sm text-muted">{{ t("budget.householdNote") }}</p>
      <label class="flex flex-col gap-xs">
        <span class="text-sm">{{ t("budget.totalLabel") }}</span>
        <TextInput v-model="formTotal" data-test="budget-total" inputmode="decimal" />
      </label>
      <fieldset class="flex flex-col gap-sm">
        <legend class="mb-xs text-sm">{{ t("budget.categories") }}</legend>
        <div v-for="(r, i) in formRows" :key="i" data-test="budget-form-row" class="flex flex-wrap items-end gap-sm">
          <p v-if="isGone(r.key)" data-test="budget-gone" class="min-w-0 flex-1 text-sm text-danger">
            {{ t("budget.gone") }}
          </p>
          <label v-else class="flex min-w-0 flex-1 flex-col gap-xs">
            <span class="sr-only">{{ t("budget.category") }}</span>
            <select
              v-model="r.key"
              class="field min-w-0"
              :style="isRefused(r.key) ? { borderColor: 'var(--color-danger)' } : undefined"
            >
              <option value="">{{ t("budget.chooseCategory") }}</option>
              <option v-if="r.key && !options" :value="r.key">{{ optionName(r.key) }}</option>
              <optgroup v-if="options?.groups.length" :label="t('budget.groups')">
                <option v-for="o in options.groups" :key="o.key" :value="o.key">{{ o.name }}</option>
              </optgroup>
              <optgroup v-if="options" :label="t('budget.ahCategories')">
                <option v-for="o in options.ah" :key="o.key" :value="o.key">{{ o.name }}</option>
              </optgroup>
            </select>
            <span v-if="isRefused(r.key)" data-test="budget-refused" class="text-sm text-danger">
              {{ t("budget.refusedRow") }}
            </span>
          </label>
          <label v-if="!isGone(r.key)" class="flex w-[8rem] flex-col gap-xs">
            <span class="sr-only">{{ t("budget.amount") }}</span>
            <TextInput v-model="r.amount" inputmode="decimal" :aria-label="t('budget.amount')" />
          </label>
          <AppButton
            data-test="budget-remove"
            :aria-label="r.key && !isGone(r.key) ? t('budget.remove', { name: optionName(r.key) }) : t('budget.removeUnnamed')"
            @click="removeRow(i)"
          >
            ×
          </AppButton>
        </div>
        <div>
          <AppButton data-test="budget-add" @click="addRow">{{ t("budget.add") }}</AppButton>
        </div>
      </fieldset>
      <p v-if="formError" role="alert" class="text-sm text-danger">{{ formError }}</p>
      <Banner v-if="failed" tone="warning">{{ t("budget.saveError") }}</Banner>
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="budget-save">{{ t("budget.save") }}</AppButton>
      </template>
    </AppDialog>
  </Panel>
</template>
