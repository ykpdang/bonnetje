import { describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { ProductRow } from "../../src/api/types";
import ProductsPage from "../../src/pages/ProductsPage.vue";

const HOUSEHOLD = `household:${HOUSEHOLD_ID}`;

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(ProductsPage, { global: { plugins: [router, i18n] } });
  await settled();
  return { wrapper, router };
}

const rows = (w: VueWrapper) => w.findAll('[data-test="product-row"]');
const titles = (w: VueWrapper) => rows(w).map((r) => r.find("[title]").text());

describe("ProductsPage estimated categories", () => {
  it("marks a product whose category is estimated", async () => {
    const db = makeDb(fixtures);
    db.lines = db.lines.map((l) => (l.webshop_id === 3001 ? { ...l, category_estimated: true } : l));
    server.use(...handlers(db));
    const { wrapper } = await mountAt("/products");
    const marked = rows(wrapper).filter((r) => r.find('[data-test="estimated-badge"]').exists());
    expect(marked.map((r) => r.find("[title]").text())).toEqual(["AH Volkoren brood"]);
  });
});

describe("ProductsPage", () => {
  it("lists a product bought only on an excluded receipt, without counting it", async () => {
    const db = makeDb(fixtures);
    const receiptIds = new Set(db.lines.filter((l) => l.webshop_id === 3001).map((l) => l.receipt_id));
    for (const r of db.receipts) if (receiptIds.has(r.id)) r.excluded = true;
    server.use(...handlers(db));
    const { wrapper } = await mountAt("/products?q=brood");
    expect(rows(wrapper)).toHaveLength(1);
    const text = rows(wrapper)[0].text();
    expect(text).toContain("AH Volkoren brood");
    expect(text).toContain("0 times");
    expect(text).toMatch(/\d+ excluded purchases?/);
    expect(text).toContain("€ 0,00");
  });

  it("lists the scope's products by total spent, with their numbers and a product link", async () => {
    const { wrapper } = await mountAt("/products");
    expect(titles(wrapper)).toEqual([
      "AH Jonge kaas",
      "AH Bananen",
      "Coca-Cola fles",
      "AH Volkoren brood",
      "AH Halfvolle melk",
      "Lays chips",
    ]);
    const cheese = rows(wrapper)[0];
    expect(cheese.text()).toContain("€ 15,97");
    expect(cheese.text()).toContain("500 g");
    expect(cheese.text()).toContain("3 times");
    expect(cheese.text()).toContain("last 17 Nov 2026");
    expect(cheese.text()).toContain("last price € 5,99");
    expect(cheese.find("a").attributes("href")).toBe("/products/1002?scope=me");
  });

  it("searches by name and keeps the search in the URL", async () => {
    const { wrapper, router } = await mountAt("/products");
    await wrapper.find('[data-test="product-search"]').setValue("  KÁAS ");
    await wrapper.find('form[role="search"]').trigger("submit");
    await settled();
    expect(router.currentRoute.value.query.q).toBe("KÁAS");
    expect(titles(wrapper)).toEqual(["AH Jonge kaas"]);
  });

  it("does not write the search into the next page's URL after leaving", async () => {
    const { wrapper, router } = await mountAt("/products");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await wrapper.find('[data-test="product-search"]').setValue("kaas");
    wrapper.unmount();
    await router.push("/receipts");
    await vi.advanceTimersByTimeAsync(5000);
    expect(router.currentRoute.value.path).toBe("/receipts");
    expect(router.currentRoute.value.query.q).toBeUndefined();
  });

  it("reads the search from the URL", async () => {
    const { wrapper } = await mountAt("/products?q=lays");
    expect(titles(wrapper)).toEqual(["Lays chips"]);
    expect((wrapper.find('[data-test="product-search"]').element as HTMLInputElement).value).toBe("lays");
  });

  it("browses the category tree, with products of the subcategories", async () => {
    const { wrapper, router } = await mountAt("/products");
    const dairy = wrapper.findAll('[data-test="category-child"]').find((b) => b.text() === "Zuivel, eieren")!;
    await dairy.trigger("click");
    await settled();
    expect(router.currentRoute.value.query.taxonomy).toBe("1101");
    expect(titles(wrapper)).toEqual(["AH Jonge kaas", "AH Halfvolle melk"]);
    expect(wrapper.find('[data-test="category-trail"]').text()).toContain("Zuivel, eieren");
    expect(wrapper.findAll('[data-test="category-child"]').map((b) => b.text())).toEqual(["Kaas", "Melk"]);
    await wrapper.find('[data-test="category-trail"] button').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.taxonomy).toBeUndefined();
    expect(rows(wrapper)).toHaveLength(6);
  });

  it("filters by a category of the overview for a period, and can drop both filters", async () => {
    const { wrapper, router } = await mountAt("/products?group=group:dairy&from=2026-11-01&to=2026-11-30");
    expect(wrapper.find('[data-test="group-filter"]').text()).toContain("Category: Zuivel");
    expect(wrapper.find('[data-test="period-filter"]').text()).toContain("Bought 1–30 Nov 2026");
    expect(titles(wrapper)).toEqual(["AH Jonge kaas", "AH Halfvolle melk"]);
    expect(rows(wrapper)[0].text()).toContain("€ 10,98");
    await wrapper.find('[data-test="period-filter"] button').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.from).toBeUndefined();
    expect(rows(wrapper)[0].text()).toContain("€ 15,97");
    await wrapper.find('[data-test="group-filter"] button').trigger("click");
    await settled();
    expect(rows(wrapper)).toHaveLength(6);
  });

  it("shows unknown products with their receipt text and links them to the fix", async () => {
    const { wrapper, router } = await mountAt(`/products?scope=${HOUSEHOLD}`);
    await wrapper.find('[data-test="category-unknown"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.group).toBe("unknown");
    expect(titles(wrapper)).toEqual(["DIV ARTIKEL"]);
    expect(rows(wrapper)[0].text()).toContain("Unknown");
    expect(rows(wrapper)[0].find("a").attributes("href")).toBe("/categories?fix=900000");
  });

  it("sorts by name, times bought and last bought", async () => {
    const { wrapper, router } = await mountAt("/products");
    const select = wrapper.find('[data-test="product-sort"]');
    await select.setValue("name");
    await settled();
    expect(router.currentRoute.value.query.sort).toBe("name");
    expect(titles(wrapper)[0]).toBe("AH Bananen");
    await select.setValue("times");
    await settled();
    expect(titles(wrapper).slice(0, 2)).toEqual(["AH Bananen", "AH Halfvolle melk"]);
  });

  it("shows the whole household in household scope", async () => {
    const { wrapper } = await mountAt(`/products?scope=${HOUSEHOLD}`);
    expect(titles(wrapper)).toEqual(expect.arrayContaining(["AH Avocado", "DIV ARTIKEL"]));
  });

  describe("all of AH", () => {
    const range = (webshop_id: number, title: string, unit_price_cents: number | null) => ({
      webshop_id,
      title,
      brand: "Merk",
      sales_unit_size: "500 g",
      image_url: null,
      shelf_cents: 250,
      unit_price_cents,
      unit_price_unit: unit_price_cents === null ? null : ("kg" as const),
      times_bought: 0,
      taxonomy_id: null,
    });

    function withRange() {
      const db = makeDb(fixtures);
      db.catalogueProducts = [range(99001, "Quinoa wit", 500), range(99002, "Amandelmelk", 300)];
      server.use(...handlers(db));
    }

    it("switches to all of AH, keeps it in the URL and shows never-bought products", async () => {
      withRange();
      const { wrapper, router } = await mountAt("/products");
      expect(wrapper.find('[data-test="source-bought"]').attributes("aria-pressed")).toBe("true");
      await wrapper.find('[data-test="source-all"]').trigger("click");
      await settled();
      expect(router.currentRoute.value.query.source).toBe("all");
      expect(titles(wrapper)).toContain("Quinoa wit");
      const quinoa = rows(wrapper).find((r) => r.text().includes("Quinoa wit"))!;
      expect(quinoa.text()).toContain("never bought");
      expect(quinoa.text()).toContain("€ 5,00/kg");
      expect(quinoa.find("a").attributes("href")).toBe("/products/99001?scope=me");
      await wrapper.find('[data-test="source-bought"]').trigger("click");
      await settled();
      expect(router.currentRoute.value.query.source).toBeUndefined();
      expect(titles(wrapper)).not.toContain("Quinoa wit");
    });

    it("reads the source from the URL, searches it and sorts it by price", async () => {
      withRange();
      const { wrapper, router } = await mountAt("/products?source=all");
      expect(wrapper.find('[data-test="source-all"]').attributes("aria-pressed")).toBe("true");
      expect(titles(wrapper).slice(0, 2)).toEqual(["AH Avocado", "AH Bananen"]);
      await wrapper.find('[data-test="product-sort"]').setValue("price");
      await settled();
      expect(router.currentRoute.value.query.sort).toBe("price");
      expect(titles(wrapper).slice(0, 2)).toEqual(["Amandelmelk", "Quinoa wit"]);
      await wrapper.find('[data-test="product-search"]').setValue("quin");
      await wrapper.find('form[role="search"]').trigger("submit");
      await settled();
      expect(titles(wrapper)).toEqual(["Quinoa wit"]);
    });

    it("says how often the scope bought a product it did buy", async () => {
      withRange();
      const { wrapper } = await mountAt("/products?source=all&q=jonge kaas");
      expect(rows(wrapper)[0].text()).toContain("bought 3 times");
    });

    it("drops the period and category list filters when switching", async () => {
      withRange();
      const { wrapper, router } = await mountAt("/products?group=group:dairy&from=2026-11-01&to=2026-11-30");
      await wrapper.find('[data-test="source-all"]').trigger("click");
      await settled();
      expect(router.currentRoute.value.query).toEqual({ source: "all" });
      expect(wrapper.find('[data-test="group-filter"]').exists()).toBe(false);
    });

    it("names the household in the switch", async () => {
      const { wrapper } = await mountAt(`/products?scope=${HOUSEHOLD}`);
      expect(wrapper.find('[data-test="source-bought"]').text()).toBe("Bought by us");
    });
  });

  it("loads more products on request", async () => {
    const make = (n: number): ProductRow => ({
      webshop_id: n,
      hq_id: n,
      title: `Product ${n}`,
      name: `P${n}`,
      brand: null,
      sales_unit_size: null,
      image_url: null,
      spent_cents: 100,
      times_bought: 1,
      excluded_times: 0,
      last_bought_at: "2026-11-03T10:00:00Z",
      shelf_price_cents: null,
      weighed: false,
      category_estimated: false,
    });
    server.use(
      http.get("/api/products", ({ request }) => {
        const offset = Number(new URL(request.url).searchParams.get("offset"));
        return HttpResponse.json({ items: [make(offset + 1)], total: 2 });
      }),
    );
    const { wrapper } = await mountAt("/products");
    expect(titles(wrapper)).toEqual(["Product 1"]);
    await wrapper.find('[data-test="show-more"]').trigger("click");
    await settled();
    expect(titles(wrapper)).toEqual(["Product 1", "Product 2"]);
    expect(wrapper.find('[data-test="show-more"]').exists()).toBe(false);
  });
});
