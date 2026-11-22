import { PALETTE_SIZE } from "../lib/colors";

/** Read a CSS custom property from the document root, falling back when unset. */
function cssVar(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

/**
 * An ECharts theme built from the design tokens.
 *
 * Call it when a chart is created and again when the color scheme changes, so
 * the chart follows light and dark mode.
 */
export function buildEChartsTheme(): Record<string, unknown> {
  const fg = cssVar("--color-fg", "#1c1917");
  const muted = cssVar("--color-muted", "#716a65");
  const line = cssVar("--color-line", "#e7e5e1");
  const raised = cssVar("--color-raised", "#ffffff");
  const font = cssVar("--font-sans", "sans-serif");
  const palette = Array.from({ length: PALETTE_SIZE }, (_, i) => cssVar(`--color-cat-${i}`, muted));

  const axis = {
    axisLine: { lineStyle: { color: line } },
    axisTick: { show: false },
    axisLabel: { color: muted, fontSize: 12 },
    splitLine: { lineStyle: { color: line } },
    nameTextStyle: { color: muted, fontSize: 12 },
  };

  return {
    color: palette,
    backgroundColor: "transparent",
    textStyle: { color: fg, fontFamily: font },
    title: { textStyle: { color: fg }, subtextStyle: { color: muted } },
    legend: { textStyle: { color: muted }, icon: "roundRect", itemWidth: 12, itemHeight: 8 },
    tooltip: {
      backgroundColor: raised,
      borderColor: line,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: fg, fontFamily: font, fontSize: 13 },
      extraCssText: "border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.12);",
    },
    categoryAxis: { ...axis, splitLine: { show: false } },
    valueAxis: { ...axis, axisLine: { show: false } },
    timeAxis: axis,
    bar: { itemStyle: { borderRadius: 0 } },
    line: { symbolSize: 6, lineStyle: { width: 2 } },
  };
}

const VAR_REF = /^var\((--[\w-]+)\)$/;

/**
 * A copy of a chart option with every `var(--name)` string replaced by the
 * variable's current value, since a canvas cannot read CSS variables.
 * Functions and other values are kept as they are.
 */
export function resolveCssColors<T>(option: T): T {
  if (typeof option === "string") {
    const ref = option.match(VAR_REF);
    return (ref ? cssVar(ref[1], option) : option) as T;
  }
  if (Array.isArray(option)) return option.map(resolveCssColors) as T;
  if (option !== null && typeof option === "object" && Object.getPrototypeOf(option) === Object.prototype) {
    return Object.fromEntries(
      Object.entries(option as Record<string, unknown>).map(([k, v]) => [k, resolveCssColors(v)]),
    ) as T;
  }
  return option;
}
