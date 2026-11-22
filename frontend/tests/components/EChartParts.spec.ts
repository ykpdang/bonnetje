import { describe, expect, it } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { server } from "../../src/mocks/node";
import { products, USER_A } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { Purchase } from "../../src/api/types";
import EChart, { ECHARTS_PARTS } from "../../src/components/EChart.vue";
import ProductPage from "../../src/pages/ProductPage.vue";

/**
 * ECharts ignores option parts whose extension is not registered, without an
 * error. These tests list the extension each option part needs and check that
 * EChart registers it.
 */

const SERIES: Record<string, unknown> = { line: LineChart, bar: BarChart, scatter: ScatterChart };
const COMPONENTS: Record<string, unknown> = { grid: GridComponent, legend: LegendComponent, tooltip: TooltipComponent };
const SERIES_PARTS: Record<string, unknown> = { markLine: MarkLineComponent };
/** Option keys that need no extension of their own. */
const PLAIN = new Set(["xAxis", "yAxis", "series", "color", "backgroundColor", "textStyle", "animation"]);
const PLAIN_SERIES = new Set([
  "type", "name", "data", "symbol", "symbolSize", "showAllSymbol", "connectNulls", "itemStyle",
  "lineStyle", "stack", "emphasis", "barMaxWidth", "label", "z",
]);

/** The extensions an option needs; throws on a part this test does not know yet. */
function partsFor(option: Record<string, any>): unknown[] {
  const parts: unknown[] = [];
  const need = (table: Record<string, unknown>, key: string) => {
    if (!(key in table)) throw new Error(`unknown option part "${key}": add it to this test and to EChart`);
    parts.push(table[key]);
  };
  for (const key of Object.keys(option)) {
    if (!PLAIN.has(key)) need(COMPONENTS, key);
  }
  for (const s of option.series ?? []) {
    need(SERIES, s.type);
    for (const key of Object.keys(s)) {
      if (!PLAIN_SERIES.has(key)) need(SERIES_PARTS, key);
    }
  }
  return parts;
}

function purchase(patch: Partial<Purchase>): Purchase {
  return {
    receipt_id: 1, user_id: USER_A, purchased_at: "2026-10-01T10:00:00Z", quantity: 1, weight_amount: null,
    weight_unit: null, unit_price_cents: null, amount_cents: 199, sales_unit_size: "500 g",
    shelf_price_cents: 199, price_per_size_cents: 199, price_per_unit_cents: 398, price_unit: "kg",
    net_cents: 199, bonus: false, excluded: false, ...patch,
  };
}

describe("EChart", () => {
  it("names unknown option parts", () => {
    expect(() => partsFor({ dataZoom: {} })).toThrow('unknown option part "dataZoom"');
  });

  it("registers every part the product chart uses", async () => {
    server.use(
      http.get("/api/products/1002", () =>
        HttpResponse.json({
          product: products[1],
          purchases: [
            purchase({ bonus: true, net_cents: 150 }),
            purchase({ purchased_at: "2026-10-08T10:00:00Z", sales_unit_size: "450 g", price_per_unit_cents: 442 }),
          ],
        }),
      ),
    );
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push("/products/1002?scope=me");
    await router.isReady();
    const wrapper = mount(ProductPage, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
    await flushPromises();
    const option = wrapper.findComponent(EChart).props("option") as Record<string, any>;
    expect(option.series.some((s: { markLine?: unknown }) => s.markLine)).toBe(true);
    for (const part of partsFor(option)) expect(ECHARTS_PARTS).toContain(part);
  });
});
