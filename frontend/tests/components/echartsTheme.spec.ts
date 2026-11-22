import { afterEach, describe, expect, it } from "vitest";
import { buildEChartsTheme, resolveCssColors } from "../../src/theme/echarts";

describe("buildEChartsTheme", () => {
  afterEach(() => document.documentElement.removeAttribute("style"));

  it("reads colors from CSS variables at call time", () => {
    const root = document.documentElement;
    root.style.setProperty("--color-fg", "#111111");
    root.style.setProperty("--color-cat-0", "#abcdef");
    const first = buildEChartsTheme() as { color: string[]; textStyle: { color: string } };
    expect(first.textStyle.color).toBe("#111111");
    expect(first.color[0]).toBe("#abcdef");

    root.style.setProperty("--color-fg", "#eeeeee");
    const second = buildEChartsTheme() as { textStyle: { color: string } };
    expect(second.textStyle.color).toBe("#eeeeee");
  });

  it("provides sixteen series colors", () => {
    expect((buildEChartsTheme() as { color: string[] }).color).toHaveLength(16);
  });
});

describe("resolveCssColors", () => {
  afterEach(() => document.documentElement.removeAttribute("style"));

  it("replaces CSS variable references and keeps everything else", () => {
    document.documentElement.style.setProperty("--color-cat-3", "#123456");
    const formatter = () => "x";
    const option = {
      series: [{ name: "Kaas", itemStyle: { color: "var(--color-cat-3)" }, data: [1, null] }],
      tooltip: { formatter },
      legend: { bottom: 0 },
    };
    const out = resolveCssColors(option);
    expect(out.series[0].itemStyle.color).toBe("#123456");
    expect(out.series[0].name).toBe("Kaas");
    expect(out.series[0].data).toEqual([1, null]);
    expect(out.tooltip.formatter).toBe(formatter);
    expect(option.series[0].itemStyle.color).toBe("var(--color-cat-3)");
  });
});
