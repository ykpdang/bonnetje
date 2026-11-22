<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from "reka-ui";
import { getISOWeek } from "date-fns";
import { getSummary } from "../api/endpoints";
import { formatPeriod, formatShortMonth, formatWeekday } from "../lib/format";
import {
  addToDay,
  amsterdamDay,
  monthWeeks,
  parseDay,
  parseRange,
  periodFor,
  yearMonths,
  type Period,
  type ViewKind,
} from "../lib/periods";
import { useScope } from "../composables/useScope";
import { usePeriodShortcuts } from "../composables/useShortcuts";
import { useToday } from "../composables/useToday";
import AppButton from "./AppButton.vue";
import TextInput from "./TextInput.vue";

const YEARS_SHOWN = 12;

const { t } = useI18n();
const { scope, kind, period, setKind, step, jump } = useScope();
const today = useToday();
usePeriodShortcuts();

const kinds: ViewKind[] = ["week", "month", "year", "range"];

/** Whether the picker under the period title is open. */
const open = ref(false);
/** A day inside what the picker shows: the month of the week grid, the year of the month grid, the last year of the year grid. */
const cursor = ref(period.value.start);
const from = ref(period.value.start);
const to = ref(period.value.end);
const rangeError = ref(false);
/** Whether All time could not find the first receipt. */
const allTimeError = ref(false);

watch(open, (isOpen) => {
  if (!isOpen) return;
  cursor.value = period.value.kind === "range" ? period.value.end : period.value.start;
  from.value = period.value.start;
  to.value = period.value.end;
  rangeError.value = false;
  allTimeError.value = false;
});

/** Switching to a range opens the picker, since a range is picked there. */
async function chooseKind(k: ViewKind) {
  await setKind(k);
  if (k === "range") open.value = true;
}

function pick(p: Period) {
  open.value = false;
  void jump(p);
}

/** Pick everything from the scope's first receipt up to today; just today without receipts. */
async function applyAllTime() {
  allTimeError.value = false;
  try {
    const { first_purchase_at: first } = await getSummary(scope.value);
    const range = parseRange(first ? amsterdamDay(first) : today.value, today.value);
    if (range) pick(range);
  } catch {
    allTimeError.value = true;
  }
}

function applyRange() {
  const range = parseRange(from.value, to.value);
  rangeError.value = range === null;
  if (range) pick(range);
}

const cursorYear = computed(() => parseDay(cursor.value).getFullYear());

const weeks = computed(() =>
  monthWeeks(cursor.value).map(({ week, days }) => ({
    week,
    number: getISOWeek(parseDay(week.start)),
    days: days.map((d) => ({ day: d, n: Number(d.slice(8)), inMonth: d.slice(0, 7) === cursor.value.slice(0, 7) })),
  })),
);
const weekdays = computed(() => monthWeeks(cursor.value)[0].days.map(formatWeekday));
const months = computed(() => yearMonths(cursor.value));
const years = computed(() =>
  Array.from({ length: YEARS_SHOWN }, (_, i) => periodFor("year", `${cursorYear.value - YEARS_SHOWN + 1 + i}-01-01`)),
);

/** The heading of the grid, with the steps of its arrows. */
const grid = computed(() => {
  switch (kind.value) {
    case "week":
      return {
        title: formatPeriod(periodFor("month", cursor.value)),
        back: t("periodPicker.previousMonth"),
        forward: t("periodPicker.nextMonth"),
        move: (n: number) => (cursor.value = addToDay(cursor.value, n, "month")),
      };
    case "month":
      return {
        title: String(cursorYear.value),
        back: t("periodPicker.previousYear"),
        forward: t("periodPicker.nextYear"),
        move: (n: number) => (cursor.value = addToDay(cursor.value, n, "year")),
      };
    default:
      return {
        title: `${years.value[0].start.slice(0, 4)}–${cursorYear.value}`,
        back: t("periodPicker.earlierYears"),
        forward: t("periodPicker.laterYears"),
        move: (n: number) => (cursor.value = addToDay(cursor.value, n * YEARS_SHOWN, "year")),
      };
  }
});

const isCurrent = (p: Period) => p.start === period.value.start && p.end === period.value.end;
const cellClass = (p: Period) =>
  isCurrent(p) ? "bg-accent text-on-accent font-semibold" : "hover:bg-surface";
const stepClass =
  "flex h-[34px] w-[34px] items-center justify-center rounded-base border border-line bg-raised shadow-[var(--shadow-card)] hover:bg-surface";
</script>

<template>
  <div class="flex flex-wrap items-center gap-sm" role="group" :aria-label="t('periodPicker.group')">
    <div class="segmented">
      <button
        v-for="k in kinds"
        :key="k"
        type="button"
        :aria-pressed="kind === k"
        class="segment"
        @click="chooseKind(k)"
      >
        {{ t(`periodPicker.${k}`) }}
      </button>
    </div>
    <div class="flex items-center gap-xs">
      <button type="button" :aria-label="t('periodPicker.previous')" :class="stepClass" @click="step(-1)">
        <svg class="size-[14px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
          <path d="m15 6-6 6 6 6" />
        </svg>
      </button>
      <PopoverRoot v-model:open="open">
        <PopoverTrigger
          data-test="period-title"
          class="flex h-[34px] min-w-32 items-center justify-center gap-sm rounded-base border border-line bg-raised px-md font-medium tabular-nums shadow-[var(--shadow-card)] hover:bg-surface"
          :aria-label="t('periodPicker.choose', { period: formatPeriod(period) })"
        >
          <span aria-live="polite">{{ formatPeriod(period) }}</span>
          <svg class="size-[14px] text-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </PopoverTrigger>
        <PopoverPortal>
          <PopoverContent
            data-test="period-popup"
            :side-offset="4"
            class="z-50 w-[18rem] rounded-card bg-raised p-md text-fg shadow-[var(--shadow-card),0_8px_24px_rgba(0,0,0,0.14)]"
          >
            <form v-if="kind === 'range'" class="flex flex-col gap-sm" @submit.prevent="applyRange">
              <label class="flex flex-col gap-xs">
                <span class="text-sm text-muted">{{ t("periodPicker.from") }}</span>
                <TextInput v-model="from" data-test="range-from" type="date" required />
              </label>
              <label class="flex flex-col gap-xs">
                <span class="text-sm text-muted">{{ t("periodPicker.to") }}</span>
                <TextInput v-model="to" data-test="range-to" type="date" required />
              </label>
              <p v-if="rangeError" role="alert" class="text-sm text-danger">{{ t("periodPicker.rangeInvalid") }}</p>
              <AppButton type="submit" variant="primary" data-test="range-apply">{{ t("periodPicker.apply") }}</AppButton>
              <AppButton type="button" data-test="range-all" @click="applyAllTime">{{ t("periodPicker.allTime") }}</AppButton>
              <p v-if="allTimeError" role="alert" class="text-sm text-danger">{{ t("periodPicker.allTimeError") }}</p>
            </form>

            <template v-else>
              <div class="mb-sm flex items-center justify-between gap-sm">
                <button type="button" data-test="grid-back" class="rounded-base px-sm py-xs hover:text-accent" :aria-label="grid.back" @click="grid.move(-1)">‹</button>
                <span data-test="grid-title" class="font-semibold">{{ grid.title }}</span>
                <button type="button" data-test="grid-forward" class="rounded-base px-sm py-xs hover:text-accent" :aria-label="grid.forward" @click="grid.move(1)">›</button>
              </div>

              <div v-if="kind === 'week'" class="flex flex-col text-sm">
                <div class="grid grid-cols-8 text-center text-muted" aria-hidden="true">
                  <span>{{ t("periodPicker.weekNumber") }}</span>
                  <span v-for="d in weekdays" :key="d">{{ d }}</span>
                </div>
                <button
                  v-for="w in weeks"
                  :key="w.week.start"
                  type="button"
                  data-test="pick-week"
                  class="grid grid-cols-8 rounded-base py-xs text-center tabular-nums"
                  :class="cellClass(w.week)"
                  :aria-pressed="isCurrent(w.week)"
                  :aria-label="formatPeriod(w.week)"
                  @click="pick(w.week)"
                >
                  <span class="text-muted">{{ w.number }}</span>
                  <span v-for="d in w.days" :key="d.day" :class="{ 'opacity-50': !d.inMonth, 'font-semibold': d.day === today }">{{ d.n }}</span>
                </button>
              </div>

              <div v-else-if="kind === 'month'" class="grid grid-cols-3 gap-xs">
                <button
                  v-for="m in months"
                  :key="m.start"
                  type="button"
                  data-test="pick-month"
                  class="rounded-base py-sm"
                  :class="cellClass(m)"
                  :aria-pressed="isCurrent(m)"
                  :aria-label="formatPeriod(m)"
                  @click="pick(m)"
                >
                  {{ formatShortMonth(m.start) }}
                </button>
              </div>

              <div v-else class="grid grid-cols-3 gap-xs">
                <button
                  v-for="y in years"
                  :key="y.start"
                  type="button"
                  data-test="pick-year"
                  class="rounded-base py-sm tabular-nums"
                  :class="cellClass(y)"
                  :aria-pressed="isCurrent(y)"
                  @click="pick(y)"
                >
                  {{ y.start.slice(0, 4) }}
                </button>
              </div>
            </template>
          </PopoverContent>
        </PopoverPortal>
      </PopoverRoot>
      <button type="button" :aria-label="t('periodPicker.next')" :class="stepClass" @click="step(1)">
        <svg class="size-[14px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
          <path d="m9 6 6 6-6 6" />
        </svg>
      </button>
    </div>
  </div>
</template>
