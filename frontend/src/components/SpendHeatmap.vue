<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getReceipts } from "../api/endpoints";
import { useAsync } from "../composables/useAsync";
import { periodQuery } from "../composables/useScope";
import { useToday } from "../composables/useToday";
import { formatDay, formatEuro, formatFullDay, formatRange, formatShortMonth, formatWeekday } from "../lib/format";
import { dailyTotals, heatWeeks, type HeatDay } from "../lib/heatmap";
import Panel from "./Panel.vue";

/**
 * Daily spending as a grid of small squares, one column per week, darker for
 * more spending. Focusing or tapping a day with receipts opens a small popover
 * with its date, amount and receipt count and a link to that day's receipts.
 * Days after today are left out.
 *
 * Only one square is in the tab order; the arrow keys move between days with
 * receipts (up and down by day, left and right by week). Escape closes the
 * popover.
 */
const props = defineProps<{
  scope: string;
  /** The first and last day shown, `YYYY-MM-DD`. */
  from: string;
  to: string;
  title: string;
  /** For a calendar year: the year, which the total names. */
  year?: number;
}>();

const { t } = useI18n();
const today = useToday();

const LEVELS = [0, 1, 2, 3, 4] as const;
/** Weekday labels on the rows of Monday, Wednesday and Friday. */
const LABELLED_ROWS = [0, 2, 4];

const last = computed(() => (props.to < today.value ? props.to : today.value));
const key = computed(() => `${props.scope}|${props.from}|${last.value}`);

const loaded = useAsync(
  async () => {
    const k = key.value;
    return { key: k, receipts: await getReceipts(props.scope, props.from, last.value) };
  },
  [key],
  true,
);

/** The loaded receipts, if they are for the scope and days shown. */
const receipts = computed(() => {
  const d = loaded.data.value;
  return d && d.key === key.value ? d.receipts : null;
});

const weeks = computed(() => {
  const r = receipts.value;
  if (!r || props.from > last.value) return [];
  return heatWeeks(props.from, last.value, dailyTotals(r));
});

const days = computed(() => weeks.value.flat().filter((d): d is HeatDay => d !== null));
const spendDays = computed(() => days.value.filter((d) => d.receipts > 0));
const total = computed(() => days.value.reduce((sum, d) => sum + d.cents, 0));

/** A month label over the first week that holds the 1st of a month, unless it would crowd the one before. */
const monthLabels = computed(() => {
  const out: { col: number; text: string }[] = [];
  weeks.value.forEach((week, col) => {
    const firstOfMonth = week.find((d) => d?.day.endsWith("-01"));
    const day = firstOfMonth ?? (col === 0 ? week.find((d) => d !== null) : undefined);
    if (!day) return;
    const prev = out.at(-1);
    if (prev && col - prev.col < 3) {
      // A short first month gives way; otherwise the earlier label stays.
      if (prev.col !== 0) return;
      out.pop();
    }
    out.push({ col, text: formatShortMonth(day.day) });
  });
  return out;
});

/** Weekday names, Monday first; 1 January 2024 was a Monday. */
const weekdayName = (i: number) => formatWeekday(`2024-01-0${i + 1}`);

const dayLink = (day: string): RouteLocationRaw => ({
  path: "/receipts",
  query: { scope: props.scope, ...periodQuery({ kind: "range", start: day, end: day }), excluded: "counted" },
});

function dayText(d: HeatDay): string {
  const day = formatFullDay(d.day);
  if (d.receipts === 0) return t("heatmap.dayNone", { day });
  return t("heatmap.day", { day, amount: formatEuro(d.cents), receipts: t("heatmap.receipts", { n: d.receipts }, d.receipts) });
}

const label = computed(() => t("heatmap.label", { range: formatRange(props.from, last.value) }));

// ---- keyboard ----

/** The day with receipts that is in the tab order: the one last focused, else the newest. */
const active = ref<string | null>(null);
const tabDay = computed(() =>
  active.value && spendDays.value.some((d) => d.day === active.value) ? active.value : (spendDays.value.at(-1)?.day ?? null),
);

const grid = ref<HTMLElement | null>(null);
const scroller = ref<HTMLElement | null>(null);

function dayNumber(day: string): number {
  return Date.UTC(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8))) / 86_400_000;
}

/** The day with receipts that an arrow key moves to from `day`, or null. */
function target(day: string, keyName: string): string | null {
  const list = spendDays.value;
  const n = dayNumber(day);
  const after = (min: number) => list.find((d) => dayNumber(d.day) >= min)?.day ?? null;
  const before = (max: number) => [...list].reverse().find((d) => dayNumber(d.day) <= max)?.day ?? null;
  switch (keyName) {
    case "ArrowDown":
      return after(n + 1);
    case "ArrowUp":
      return before(n - 1);
    case "ArrowRight":
      return after(n + 7);
    case "ArrowLeft":
      return before(n - 7);
    case "Home":
      return list[0]?.day ?? null;
    case "End":
      return list.at(-1)?.day ?? null;
    default:
      return null;
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Escape") return onEscape(event);
  const from = (event.target as HTMLElement).dataset?.day;
  if (!from) return;
  const to = target(from, event.key);
  if (!to) return;
  event.preventDefault();
  active.value = to;
  void nextTick(() => grid.value?.querySelector<HTMLElement>(`[data-day="${to}"]`)?.focus());
}

// ---- popover ----

const POPOVER_WIDTH = 224;
const popover = ref<HTMLElement | null>(null);
const selected = ref<string | null>(null);
let keepClosed = false;
const popoverPos =ref({ top: 0, left: 0 });
const selectedDay = computed(() => spendDays.value.find((d) => d.day === selected.value) ?? null);

function select(d: HeatDay, cell: HTMLElement) {
  const rect = cell.getBoundingClientRect();
  const margin = 8;
  const centered = rect.left + rect.width / 2 - POPOVER_WIDTH / 2;
  const left = Math.min(Math.max(margin, centered), window.innerWidth - POPOVER_WIDTH - margin);
  popoverPos.value = { top: rect.bottom + 6, left };
  selected.value = d.day;
}

function onCellFocus(d: HeatDay, event: FocusEvent) {
  active.value = d.day;
  if (keepClosed) return;
  select(d, event.currentTarget as HTMLElement);
}

function close() {
  selected.value = null;
}

function onDocumentPointerdown(event: Event) {
  const node = event.target as Node;
  if (grid.value?.contains(node) || popover.value?.contains(node)) return;
  close();
}

function onFocusout(event: FocusEvent) {
  const next = event.relatedTarget as Node | null;
  if (!next) return;
  if (grid.value?.contains(next) || popover.value?.contains(next)) return;
  close();
}

function onEscape(event: KeyboardEvent) {
  const day = selected.value;
  if (!day) return;
  event.preventDefault();
  close();
  // Returning focus to the day must not open the popover again.
  keepClosed = true;
  grid.value?.querySelector<HTMLElement>(`[data-day="${day}"]`)?.focus();
  keepClosed = false;
}

onMounted(() => document.addEventListener("pointerdown", onDocumentPointerdown));
onBeforeUnmount(() => document.removeEventListener("pointerdown", onDocumentPointerdown));
watch(key, close);

// Show the newest weeks first on a narrow screen.
watch(weeks, async (w) => {
  if (!w.length) return;
  await nextTick();
  const el = scroller.value;
  if (el) el.scrollLeft = el.scrollWidth;
});

const cellStyle = (col: number, row: number, level: number) => ({
  gridColumn: String(col + 2),
  gridRow: String(row + 2),
  backgroundColor: `var(--color-heat-${level})`,
});
const cellClass = "size-[var(--cell)] rounded-[2px] shadow-[inset_0_0_0_1px_rgba(0,0,0,0.06)]";
</script>

<template>
  <Panel data-test="heatmap" :title="title">
    <p v-if="loaded.error.value" class="text-muted">{{ t("heatmap.loadError") }}</p>
    <p v-else-if="!receipts" role="status" class="text-muted">{{ t("heatmap.loading") }}</p>
    <template v-else>
      <i18n-t
        :keypath="year === undefined ? 'heatmap.totalRange' : 'heatmap.totalYear'"
        scope="global"
        tag="p"
        class="mb-md"
        data-test="heatmap-total"
      >
        <template #amount>
          <strong class="font-bold tabular-nums">{{ formatEuro(total) }}</strong>
        </template>
        <template #year>{{ year }}</template>
        <template #from>{{ formatDay(from) }}</template>
        <template #to>{{ formatDay(last) }}</template>
      </i18n-t>

      <div ref="scroller" class="-mx-lg overflow-x-auto px-lg pb-xs">
        <div
          ref="grid"
          role="group"
          :aria-label="label"
          data-test="heatmap-grid"
          class="grid w-max gap-[3px] text-[11px] leading-none text-muted [--cell:14px]"
          :style="{
            gridTemplateColumns: `auto repeat(${weeks.length}, var(--cell))`,
            gridTemplateRows: `auto repeat(7, var(--cell))`,
          }"
          @keydown="onKeydown"
          @focusout="onFocusout"
        >
          <span
            v-for="m in monthLabels"
            :key="m.col"
            aria-hidden="true"
            class="whitespace-nowrap pb-xs"
            :style="{ gridColumn: `${m.col + 2} / span ${Math.min(3, weeks.length - m.col)}`, gridRow: '1' }"
          >{{ m.text }}</span>
          <span
            v-for="row in LABELLED_ROWS"
            :key="row"
            aria-hidden="true"
            class="flex items-center pr-xs"
            :style="{ gridColumn: '1', gridRow: String(row + 2) }"
          >{{ weekdayName(row) }}</span>
          <template v-for="(week, col) in weeks" :key="col">
            <template v-for="(d, row) in week" :key="row">
              <button
                v-if="d && d.receipts > 0"
                type="button"
                data-test="heatmap-day"
                :data-day="d.day"
                :data-level="d.level"
                :aria-label="dayText(d)"
                :aria-expanded="selected === d.day"
                :tabindex="d.day === tabDay ? 0 : -1"
                :class="[cellClass, 'block cursor-pointer p-0']"
                :style="cellStyle(col, row, d.level)"
                @focus="onCellFocus(d, $event)"
                @click="select(d, $event.currentTarget as HTMLElement)"
              />
              <span
                v-else-if="d"
                aria-hidden="true"
                :data-day="d.day"
                data-level="0"
                :title="dayText(d)"
                :class="cellClass"
                :style="cellStyle(col, row, 0)"
              />
            </template>
          </template>
        </div>
      </div>

      <div
        v-if="selectedDay"
        ref="popover"
        role="group"
        data-test="heatmap-popover"
        :aria-label="t('heatmap.popover')"
        class="fixed z-20 flex w-56 flex-col gap-xs rounded-base border border-line bg-raised p-md text-[13px] text-fg shadow-lg"
        :style="{ top: `${popoverPos.top}px`, left: `${popoverPos.left}px` }"
        @keydown.esc="onEscape"
        @focusout="onFocusout"
      >
        <strong data-test="heatmap-popover-day">{{ formatFullDay(selectedDay.day) }}</strong>
        <span class="tabular-nums" data-test="heatmap-popover-amount">
          {{ formatEuro(selectedDay.cents) }}, {{ t("heatmap.receipts", { n: selectedDay.receipts }, selectedDay.receipts) }}
        </span>
        <RouterLink :to="dayLink(selectedDay.day)" data-test="heatmap-popover-link" class="font-bold text-accent underline">
          {{ t("heatmap.view") }}
        </RouterLink>
      </div>

      <div class="mt-sm flex items-center justify-end gap-[3px] text-[12px] text-muted">
        <span class="mr-xs">{{ t("heatmap.less") }}</span>
        <span
          v-for="level in LEVELS"
          :key="level"
          aria-hidden="true"
          class="size-[11px] rounded-[2px] shadow-[inset_0_0_0_1px_rgba(0,0,0,0.06)]"
          :style="{ backgroundColor: `var(--color-heat-${level})` }"
        />
        <span class="ml-xs">{{ t("heatmap.more") }}</span>
      </div>
    </template>
  </Panel>
</template>
