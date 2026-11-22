<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useToday } from "../../composables/useToday";
import { formatPeriod } from "../../lib/format";
import {
  bonusLinkOf,
  budgetMonthOf,
  habitsLinkOf,
  heatmapOf,
  inflationKindOf,
  lastDayOf,
  offersLinkOf,
  yearOf,
} from "../../lib/insightPeriods";
import type { WidgetId } from "../../lib/overviewLayout";
import type { Period } from "../../lib/periods";
import BudgetPanel from "../BudgetPanel.vue";
import DepositsPanel from "../DepositsPanel.vue";
import FindingsPanel from "../FindingsPanel.vue";
import HabitsLine from "../HabitsLine.vue";
import InflationPanel from "../InflationPanel.vue";
import SpendHeatmap from "../SpendHeatmap.vue";
import YearReviewPanel from "../YearReviewPanel.vue";
import SavedPanel from "../savings/SavedPanel.vue";
import StapleOffersPanel from "../savings/StapleOffersPanel.vue";
import ExcludedNote from "./ExcludedNote.vue";
import OverviewCategories from "./OverviewCategories.vue";
import OverviewMembers from "./OverviewMembers.vue";
import OverviewSummary from "./OverviewSummary.vue";
import OverviewTopProducts from "./OverviewTopProducts.vue";

/** One widget of the overview, for the scope and period shown. A widget with nothing to show renders nothing. */
const props = defineProps<{ id: WidgetId; scope: string; period: Period }>();

const { t } = useI18n();
const today = useToday();

const budgetMonth = computed(() => budgetMonthOf(props.period));
const inflationKind = computed(() => inflationKindOf(props.period));
const heatmap = computed(() => heatmapOf(props.period, today.value, t));
</script>

<template>
  <ExcludedNote v-if="id === 'excluded-note'" :scope="scope" :period="period" />
  <OverviewSummary v-else-if="id === 'summary'" />
  <HabitsLine
    v-else-if="id === 'habits-line'"
    :scope="scope"
    :date="lastDayOf(period, today)"
    :more-to="habitsLinkOf(scope, period)"
  />
  <OverviewCategories v-else-if="id === 'categories'" />
  <OverviewTopProducts v-else-if="id === 'top-products'" />
  <StapleOffersPanel v-else-if="id === 'offers'" compact :scope="scope" :more-to="offersLinkOf(scope)" />
  <FindingsPanel v-else-if="id === 'findings'" :scope="scope" :period="period" />
  <OverviewMembers v-else-if="id === 'members'" />
  <SavedPanel
    v-else-if="id === 'saved'"
    :scope="scope"
    :from="period.start"
    :to="period.end"
    :period-label="formatPeriod(period)"
    :details-to="bonusLinkOf(scope, period)"
  />
  <BudgetPanel v-else-if="id === 'budget' && budgetMonth" :scope="scope" :month="budgetMonth" />
  <InflationPanel v-else-if="id === 'inflation' && inflationKind" :scope="scope" :kind="inflationKind" :date="period.start" />
  <DepositsPanel v-else-if="id === 'deposits'" :scope="scope" :from="period.start" :to="period.end" />
  <YearReviewPanel v-else-if="id === 'year-review'" :scope="scope" :year="yearOf(period, today)" />
  <SpendHeatmap
    v-else-if="id === 'heatmap'"
    :scope="scope"
    :from="heatmap.from"
    :to="heatmap.to"
    :year="heatmap.year"
    :title="heatmap.title"
  />
</template>
