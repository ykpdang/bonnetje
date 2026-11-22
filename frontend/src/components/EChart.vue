<script lang="ts">
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

/** The parts of ECharts' click event that pages use. */
export interface ChartClick {
  /** "series" for a data item such as a bar segment, "xAxis" for an axis label. */
  componentType?: string;
  seriesIndex?: number;
  dataIndex?: number;
  seriesName?: string;
  /** For an axis label, the label text. */
  value?: unknown;
}

/**
 * The ECharts extensions every chart may use. ECharts ignores an option part,
 * such as a markLine or a scatter series, whose extension is not registered.
 */
export const ECHARTS_PARTS = [
  BarChart,
  LineChart,
  ScatterChart,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  CanvasRenderer,
];
</script>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { use } from "echarts/core";
import type { EChartsOption } from "echarts";
import VChart from "vue-echarts";
import { buildEChartsTheme, resolveCssColors } from "../theme/echarts";
import { themeEpoch } from "../theme/theme";

use(ECHARTS_PARTS);

/** The option may use token colors such as "var(--color-cat-3)"; they are resolved here. */
const props = defineProps<{ option: EChartsOption; height: string }>();
/** A click on a data item, such as a bar segment, or on an axis label. */
const emit = defineEmits<{ click: [params: ChartClick] }>();

const theme = ref(buildEChartsTheme());
/** Bumped when the color scheme changes, so token colors are read again. */
const scheme = ref(0);

const resolved = computed(() => {
  void scheme.value;
  return resolveCssColors(props.option);
});

// Rebuild the theme when the system switches between light and dark.
const query =
  typeof window !== "undefined" && window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: dark)")
    : null;
function refreshTheme() {
  theme.value = buildEChartsTheme();
  scheme.value++;
}
onMounted(() => query?.addEventListener("change", refreshTheme));
onBeforeUnmount(() => query?.removeEventListener("change", refreshTheme));
// Also when the theme is switched in Settings.
watch(themeEpoch, refreshTheme);
</script>

<template>
  <VChart
    :option="resolved"
    :theme="theme"
    autoresize
    :style="{ height, width: '100%' }"
    @click="(params: ChartClick) => emit('click', params)"
  />
</template>
