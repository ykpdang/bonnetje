<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { getSummary } from "../api/endpoints";
import BudgetPanel from "../components/BudgetPanel.vue";
import DepositsPanel from "../components/DepositsPanel.vue";
import FindingsPanel from "../components/FindingsPanel.vue";
import HabitsPanel from "../components/HabitsPanel.vue";
import InflationPanel from "../components/InflationPanel.vue";
import PeriodPicker from "../components/PeriodPicker.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import SpendHeatmap from "../components/SpendHeatmap.vue";
import YearReviewPanel from "../components/YearReviewPanel.vue";
import ExcludedNote from "../components/overview/ExcludedNote.vue";
import SavedPanel from "../components/savings/SavedPanel.vue";
import { useAsync } from "../composables/useAsync";
import { useScope } from "../composables/useScope";
import { useToday } from "../composables/useToday";
import { formatPeriod } from "../lib/format";
import { bonusLinkOf, budgetMonthOf, heatmapOf, inflationKindOf, lastDayOf, yearOf } from "../lib/insightPeriods";

/**
 * The insights in one place, for the scope and period in the URL: shopping
 * habits, unusual things, the budget's pace, personal inflation, bonus savings,
 * deposits, the year review and the spending per day.
 */
const { t } = useI18n();
const { scope, period, resetOnNotFound } = useScope();
const today = useToday();

// Only to notice a household that is gone; the panels load their own data.
const summary = useAsync(() => getSummary(scope.value), [scope]);
resetOnNotFound(summary.error);

const budgetMonth = computed(() => budgetMonthOf(period.value));
const inflationKind = computed(() => inflationKindOf(period.value));
const heatmap = computed(() => heatmapOf(period.value, today.value, t));
const lastDay = computed(() => lastDayOf(period.value, today.value));
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("insights.title") }}</h1>
    <div class="flex flex-wrap items-center gap-md">
      <ScopeSwitcher />
      <PeriodPicker class="md:ml-auto" />
    </div>
    <p class="text-[13px] text-muted">{{ t("insights.intro") }}</p>
    <ExcludedNote :scope="scope" :period="period" />

    <div data-test="insights" class="grid items-start gap-[20px] md:grid-cols-2">
      <HabitsPanel class="md:col-span-2" :scope="scope" :date="lastDay" />
      <FindingsPanel :scope="scope" :period="period" />
      <BudgetPanel v-if="budgetMonth" :scope="scope" :month="budgetMonth" />
      <InflationPanel v-if="inflationKind" :scope="scope" :kind="inflationKind" :date="period.start" />
      <SavedPanel
        :scope="scope"
        :from="period.start"
        :to="period.end"
        :period-label="formatPeriod(period)"
        :details-to="bonusLinkOf(scope, period)"
      />
      <DepositsPanel :scope="scope" :from="period.start" :to="period.end" />
      <YearReviewPanel :scope="scope" :year="yearOf(period, today)" />
      <SpendHeatmap
        class="md:col-span-2"
        :scope="scope"
        :from="heatmap.from"
        :to="heatmap.to"
        :year="heatmap.year"
        :title="heatmap.title"
      />
    </div>
  </div>
</template>
