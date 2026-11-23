import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import App from "../../src/App.vue";
import { useScopeNotice } from "../../src/composables/useScope";
import ReceiptPage from "../../src/pages/ReceiptPage.vue";
import ReceiptsPage from "../../src/pages/ReceiptsPage.vue";

async function mountAt(component: typeof ReceiptsPage | typeof ReceiptPage, path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(component, { global: { plugins: [router, i18n] } });
  await settled();
  return wrapper;
}

const LIST = "/receipts?scope=me&period=month&date=2026-11-15";

describe("ReceiptsPage", () => {
  it("lists the November receipts of the scope, newest first", async () => {
    const wrapper = await mountAt(ReceiptsPage, LIST);
    const rows = wrapper.findAll('[data-test="receipt"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain("17 Nov");
    expect(rows[0].text()).toContain("11:00");
    expect(rows[0].text()).toContain("AH Centrum, Amsterdam");
    expect(rows[0].text()).toContain("4 items");
    expect(rows[0].text()).toContain("€ 12,01");
    expect(rows[1].text()).toContain("3 Nov");
    expect(rows[0].find("a").attributes("href")).toContain("/receipts/5");
  });

  it("shows the member in household scope only", async () => {
    const household = await mountAt(
      ReceiptsPage,
      `/receipts?scope=household:${HOUSEHOLD_ID}&period=month&date=2026-11-15`,
    );
    const rows = household.findAll('[data-test="receipt"]');
    expect(rows).toHaveLength(3);
    expect(rows[1].text()).toContain("Ben");
    expect(rows[0].text()).toContain("Anna");

    const me = await mountAt(ReceiptsPage, LIST);
    expect(me.text()).not.toContain("Anna");
  });

  it("links the CSV export for the scope and period", async () => {
    const wrapper = await mountAt(ReceiptsPage, LIST);
    const link = wrapper.find("a[download]");
    expect(link.attributes("href")).toBe("/api/export.csv?scope=me&from=2026-11-01&to=2026-11-30");
    expect(link.text()).toBe("Export CSV");
  });

  it("has no CSV export in the demo, which cannot download it", async () => {
    vi.stubEnv("VITE_DEMO", "1");
    const wrapper = await mountAt(ReceiptsPage, LIST);
    expect(wrapper.findAll('[data-test="receipt"]')).toHaveLength(2);
    expect(wrapper.find("a[download]").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("Export CSV");
  });

  it("shows an empty state without receipts", async () => {
    const wrapper = await mountAt(ReceiptsPage, "/receipts?scope=me&period=month&date=2020-01-15");
    expect(wrapper.findAll('[data-test="receipt"]')).toHaveLength(0);
    expect(wrapper.text()).toContain("No receipts in this period");
  });

  it("shows an error when loading fails", async () => {
    server.use(http.get("/api/receipts", () => HttpResponse.json({ error: "x" }, { status: 500 })));
    const wrapper = await mountAt(ReceiptsPage, LIST);
    expect(wrapper.text()).toContain("Could not load your receipts");
  });
});

describe("ReceiptsPage sort and filters", () => {
  const HOUSEHOLD_LIST = `/receipts?scope=household:${HOUSEHOLD_ID}&period=month&date=2026-11-15`;

  async function mountList(path: string) {
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push(path);
    await router.isReady();
    const wrapper = mount(ReceiptsPage, { global: { plugins: [router, i18n] } });
    await settled();
    return { wrapper, router };
  }

  const totals = (w: ReturnType<typeof mount>) =>
    w.findAll('[data-test="receipt"]').map((r) => r.text().match(/€ [\d,]+/)![0]);

  it("sorts by total, items and store through the URL", async () => {
    const { wrapper, router } = await mountList(HOUSEHOLD_LIST);
    const select = wrapper.find('[data-test="receipt-sort"]');
    await select.setValue("totalAsc");
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ sort: "total", order: "asc" });
    expect(totals(wrapper)).toEqual(["€ 11,52", "€ 12,01", "€ 15,39"]);
    await select.setValue("itemsDesc");
    await settled();
    expect(totals(wrapper)[0]).toBe("€ 15,39");
    await select.setValue("storeDesc");
    await settled();
    expect(wrapper.findAll('[data-test="receipt"]')[0].text()).toContain("AH Oost");
  });

  it("filters by total in euros", async () => {
    const { wrapper, router } = await mountList(HOUSEHOLD_LIST);
    const min = wrapper.find('[data-test="min-total"]');
    await min.setValue("12,50");
    await min.trigger("change");
    await settled();
    expect(router.currentRoute.value.query.min_total).toBe("12,50");
    expect(totals(wrapper)).toEqual(["€ 15,39"]);
  });

  it("filters by the number of items", async () => {
    const { wrapper } = await mountList(`${HOUSEHOLD_LIST}&min_items=4&max_items=4`);
    expect(totals(wrapper)).toEqual(["€ 12,01", "€ 11,52"]);
    expect((wrapper.find('[data-test="min-items"]').element as HTMLInputElement).value).toBe("4");
  });

  it("filters by one or more stores of the scope", async () => {
    const { wrapper, router } = await mountList(HOUSEHOLD_LIST);
    const options = wrapper.findAll('[data-test="store-option"]');
    expect(options.map((o) => o.attributes("value"))).toEqual(["AH Centrum, Amsterdam", "AH Oost, Amsterdam"]);
    await options[1].setValue(true);
    await settled();
    expect(router.currentRoute.value.query.store).toEqual(["AH Oost, Amsterdam"]);
    expect(totals(wrapper)).toEqual(["€ 11,52"]);
    await wrapper.findAll('[data-test="store-option"]')[0].setValue(true);
    await settled();
    expect(totals(wrapper)).toHaveLength(3);
  });

  it("combines filters with a custom range and resets them without touching the period", async () => {
    const { wrapper, router } = await mountList(
      `/receipts?scope=household:${HOUSEHOLD_ID}&period=range&from=2026-11-01&to=2026-11-12&store=AH%20Centrum%2C%20Amsterdam`,
    );
    expect(totals(wrapper)).toEqual(["€ 15,39"]);
    await wrapper.find('[data-test="reset-filters"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query).toEqual({
      scope: `household:${HOUSEHOLD_ID}`,
      period: "range",
      from: "2026-11-01",
      to: "2026-11-12",
    });
    expect(totals(wrapper)).toEqual(["€ 11,52", "€ 15,39"]);
    expect(wrapper.find('[data-test="reset-filters"]').exists()).toBe(false);
  });

  it("ignores a minimum above its maximum and says so", async () => {
    const { wrapper } = await mountList(`${HOUSEHOLD_LIST}&min_total=20&max_total=10`);
    expect(wrapper.find('[data-test="bad-range"]').exists()).toBe(true);
    expect(totals(wrapper)).toHaveLength(3);
  });

  it("says when no receipt matches the filters", async () => {
    const { wrapper } = await mountList(`${LIST}&min_total=500`);
    expect(wrapper.text()).toContain("No receipts in this period match the filters.");
  });

  it("reads dots between thousands in a euro amount", async () => {
    const { wrapper } = await mountList(`${LIST}&min_total=1.000,50`);
    expect(wrapper.text()).toContain("No receipts in this period match the filters.");
  });

  it("does not blame filters for an empty period when only a sort is chosen", async () => {
    const { wrapper } = await mountList("/receipts?scope=me&period=month&date=2020-01-15&sort=total");
    expect(wrapper.text()).toContain("No receipts in this period");
    expect(wrapper.text()).not.toContain("match the filters");
  });

  it("links a receipt with the list's query, so its back link returns to the same list", async () => {
    const { wrapper } = await mountList(`${LIST}&sort=total`);
    const href = wrapper.find('[data-test="receipt"] a').attributes("href");
    expect(href).toContain("sort=total");
    expect(href).toContain("period=month");
  });
});

describe("unknown scope", () => {
  // The notice is shared app state; start each test without it.
  afterEach(() => useScopeNotice().dismiss());

  async function mountApp(path: string) {
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push(path);
    await router.isReady();
    const wrapper = mount(App, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
    await settled();
    await settled();
    return { wrapper, router };
  }

  it("goes back to your own spending with a notice for a household you are not in", async () => {
    const { wrapper, router } = await mountApp("/receipts?scope=household:gone&period=month&date=2026-11-15");
    expect(router.currentRoute.value.query.scope).toBe("me");
    expect(router.currentRoute.value.query.period).toBe("month");
    expect(wrapper.find('[data-test="scope-reset"]').text()).toContain("no longer available");
    expect(wrapper.findAll('[data-test="receipt"]')).toHaveLength(2);
    wrapper.unmount();
  });

  it("goes back to your own spending when the API does not know the household", async () => {
    server.use(
      http.get("/api/receipts", ({ request }) => {
        if (new URL(request.url).searchParams.get("scope") !== "me") {
          return HttpResponse.json({ detail: "not_found", message: "Not found" }, { status: 404 });
        }
      }),
    );
    const { wrapper, router } = await mountApp(`/receipts?scope=household:${HOUSEHOLD_ID}&period=month&date=2026-11-15`);
    expect(router.currentRoute.value.query.scope).toBe("me");
    expect(wrapper.find('[data-test="scope-reset"]').exists()).toBe(true);
    expect(wrapper.text()).not.toContain("Could not load your receipts");
    wrapper.unmount();
  });

  it("has no notice for a valid scope", async () => {
    const { wrapper } = await mountApp(LIST);
    expect(wrapper.find('[data-test="scope-reset"]').exists()).toBe(false);
    wrapper.unmount();
  });
});

describe("ReceiptPage", () => {
  it("shows a line with its negative discount share and net", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/3?scope=me&period=month&date=2026-11-15");
    const row = wrapper.findAll("tbody tr").find((r) => r.text().includes("AH Jonge kaas"))!;
    expect(row.text()).toContain("€ 5,99");
    expect(row.text()).toContain("€ -1,00");
    expect(row.text()).toContain("€ 4,99");
    expect(row.text()).toContain("Zuivel, eieren › Kaas › Jonge kaas");
    expect(row.find('[data-test="line-product"]').attributes("href")).toBe("/products/1002?scope=me");
    expect(row.find('[data-test="line-category"]').attributes("href")).toBe("/products?scope=me&taxonomy=121");
  });

  it("links a line without a product to its fix, not to a product", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/4?scope=me&period=month&date=2026-11-15");
    const row = wrapper.findAll("tbody tr").find((r) => r.text().includes("DIV ARTIKEL"))!;
    expect(row.find('[data-test="line-product"]').exists()).toBe(false);
    expect(row.find('[data-test="line-fix"]').attributes("href")).toBe("/categories?fix=900000");
    expect(row.find('[data-test="line-fix"]').text()).toBe("Unknown");
  });

  it("shows the store, day and time, and links back to the same list", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/5?scope=me&period=month&date=2026-11-15&sort=total");
    expect(wrapper.find("h1").text()).toBe("AH Centrum, Amsterdam");
    expect(wrapper.find('[data-test="receipt-time"]').text()).toContain("17 Nov");
    expect(wrapper.find('[data-test="receipt-time"]').text()).toContain("11:00");
    const back = wrapper.findAll("a").find((a) => a.text() === "All receipts")!;
    expect(back.attributes("href")).toContain("sort=total");
    expect(back.attributes("href")).toContain("date=2026-11-01");
  });

  it("lists the discounts and the totals that add up", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/4?scope=me&period=month&date=2026-11-15");
    const discounts = wrapper.find('[data-test="discounts"]');
    expect(discounts.text()).toContain("AH Avocado");
    expect(discounts.text()).toContain("€ -0,98");
    const totals = wrapper.find('[data-test="totals"]');
    expect(totals.text()).toContain("Savings stamps");
    expect(totals.text()).toContain("€ 0,50");
    expect(totals.text()).toContain("Adjustments");
    expect(totals.text()).toContain("€ 0,05");
    expect(totals.text()).toContain("€ 11,52");
  });

  it("omits stamps and deposit lines when they are zero", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/5?scope=me&period=month&date=2026-11-15");
    const totals = wrapper.find('[data-test="totals"]');
    expect(totals.text()).not.toContain("Savings stamps");
    expect(totals.text()).not.toContain("Adjustments");
    expect(totals.text()).toContain("Statiegeld");
    expect(totals.text()).toContain("€ 12,01");
  });

  it("links the CSV export", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/3?scope=me&period=month&date=2026-11-15");
    expect(wrapper.find("a[download]").attributes("href")).toBe(
      "/api/export.csv?scope=me&from=2026-11-01&to=2026-11-30",
    );
  });

  it("shows an error for an unknown receipt", async () => {
    const wrapper = await mountAt(ReceiptPage, "/receipts/999?scope=me");
    expect(wrapper.text()).toContain("Could not load this receipt");
  });
});
