import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { productExtras, products, USER_A } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { ProductDetail, Purchase } from "../../src/api/types";
import EChart from "../../src/components/EChart.vue";
import ProductPage from "../../src/pages/ProductPage.vue";

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(ProductPage, {
    global: { plugins: [router, i18n], stubs: { EChart: true } },
  });
  await settled();
  return wrapper;
}

type Wrapper = Awaited<ReturnType<typeof mountAt>>;

/** The purchases table; the facts panel has a nutrition table of its own. */
const purchaseTable = (w: Wrapper) =>
  w.findAll("table").find((t) => !t.element.closest('[data-test="product-facts"]'))!;
const tableRows = (w: Wrapper) => purchaseTable(w).findAll("tbody tr");
const cell = (w: Wrapper, row: number, column: string) => {
  const headers = purchaseTable(w).findAll("thead th").map((th) => th.text());
  return tableRows(w)[row].findAll("td")[headers.indexOf(column)].text();
};
const chartOption = (w: Wrapper) => w.findComponent(EChart).props("option") as Record<string, any>;
const series = (w: Wrapper, name: string) =>
  chartOption(w).series.find((s: { name: string }) => s.name === name);
const tooltip = (w: Wrapper, index: number) =>
  chartOption(w).tooltip.formatter([{ dataIndex: index }]) as string;

function purchase(patch: Partial<Purchase>): Purchase {
  return {
    receipt_id: 1,
    user_id: USER_A,
    purchased_at: "2026-11-01T10:00:00Z",
    quantity: 1,
    weight_amount: null,
    weight_unit: null,
    unit_price_cents: null,
    amount_cents: 0,
    sales_unit_size: null,
    shelf_price_cents: null,
    price_per_size_cents: null,
    price_per_unit_cents: null,
    price_unit: null,
    net_cents: 0,
    bonus: false,
    excluded: false,
    ...patch,
  };
}

function serve(webshopId: number, purchases: Purchase[]) {
  server.use(
    http.get(`/api/products/${webshopId}`, () =>
      HttpResponse.json({ product: products.find((p) => p.webshop_id === webshopId), purchases }),
    ),
  );
}

/** Loose broccoli sold "los per 500 g": the receipt's price is per kg. */
const BROCCOLI = purchase({
  weight_amount: 0.799,
  weight_unit: "KG",
  unit_price_cents: 378,
  amount_cents: 302,
  net_cents: 302,
  sales_unit_size: "los per 500 g",
  shelf_price_cents: 378,
  price_per_size_cents: 189,
  price_per_unit_cents: 378,
  price_unit: "kg",
});

describe("ProductPage", () => {
  it("lists a purchase on an excluded receipt, marked, and says so in its tooltip", async () => {
    serve(1001, [
      purchase({ receipt_id: 7, excluded: true, shelf_price_cents: 235, price_per_size_cents: 235 }),
      purchase({ receipt_id: 8, purchased_at: "2026-11-08T10:00:00Z" }),
    ]);
    const wrapper = await mountAt("/products/1001?scope=me");
    const chips = wrapper.findAll('[data-test="excluded-chip"]');
    expect(chips).toHaveLength(1);
    expect(chips[0].text()).toBe("Excluded from statistics");
    // Newest first: the receipt of 8 Nov is on top, so the marked one is the second row.
    expect(tableRows(wrapper)[1].find('[data-test="excluded-chip"]').exists()).toBe(true);
    expect(tooltip(wrapper, 0)).toContain("Excluded from statistics");
    expect(tooltip(wrapper, 1)).not.toContain("Excluded from statistics");
  });

  it("escapes HTML from AH in the tooltip", async () => {
    serve(1001, [purchase({ sales_unit_size: "<img src=x onerror=alert(1)>" })]);
    const wrapper = await mountAt("/products/1001?scope=me");
    const tip = tooltip(wrapper, 0);
    expect(tip).not.toContain("<img");
    expect(tip).toContain("&lt;img src=x onerror=alert(1)&gt;");
    const box = document.createElement("div");
    box.innerHTML = tip;
    expect(box.querySelector("img")).toBeNull();
  });

  it("shows the product details", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find("h1").text()).toBe("AH Halfvolle melk");
    expect(wrapper.text()).toContain("Zuivel, eieren › Melk › Halfvolle melk");
  });

  it("lists 4 purchases newest first", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    const rows = tableRows(wrapper);
    expect(rows).toHaveLength(4);
    expect(rows[0].text()).toContain("17 Nov");
    expect(rows[3].text()).toContain("12 Nov 2025");
  });

  it("links each purchase to its receipt and shows the time, as two receipts can share a day", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    const links = wrapper.findAll('[data-test="purchase-receipt"]');
    expect(links[0].attributes("href")).toBe("/receipts/5?scope=me");
    expect(links[0].text().replace(/\s/g, " ")).toMatch(/^Tue 17 Nov(, 2026)?, 11:00$|^Tue, 17 Nov 2026, 11:00$/);
    expect(links[3].attributes("href")).toBe("/receipts/6?scope=me");
  });

  it("links each level of the category path to its products", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    const links = wrapper.findAll('[data-test="category-path"] a');
    expect(links.map((a) => a.attributes("href"))).toEqual([
      "/products?scope=me&taxonomy=1101",
      "/products?scope=me&taxonomy=11",
      "/products?scope=me&taxonomy=111",
    ]);
  });

  it("shows shelf price and paid after bonus side by side", async () => {
    const wrapper = await mountAt("/products/1002?scope=me");
    const headers = wrapper.find("thead").text();
    expect(headers).toContain("Shelf price");
    expect(headers).toContain("Paid after bonus");
    // Newest first: 17 Nov without bonus, then two bonus purchases at € 1,00 off.
    expect(cell(wrapper, 0, "Shelf price")).toBe("€ 5,99 · € 11,98/kg");
    expect(cell(wrapper, 1, "Shelf price")).toBe("€ 5,99 · € 11,98/kg");
    expect(cell(wrapper, 1, "Paid after bonus")).toBe("€ 4,99");
    expect(cell(wrapper, 1, "Size")).toBe("500 g");
  });

  it("draws the shelf price of single items, which have no unit price on the receipt", async () => {
    serve(1001, [
      purchase({ amount_cents: 235, net_cents: 235, shelf_price_cents: 235, price_per_size_cents: 235 }),
      purchase({
        purchased_at: "2026-11-08T10:00:00Z",
        amount_cents: 235,
        net_cents: 200,
        shelf_price_cents: 235,
        price_per_size_cents: 235,
        bonus: true,
      }),
    ]);
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per item");
    expect(series(wrapper, "Shelf price").data).toEqual([2.35, 2.35]);
    expect(series(wrapper, "Paid after bonus").data).toEqual([2.35, 2]);
    expect(series(wrapper, "Bonus").data).toEqual([null, 2.35]);
    expect(cell(wrapper, 0, "Shelf price")).toBe("€ 2,35");
    expect(cell(wrapper, 0, "Paid after bonus")).toBe("€ 2,00");
  });

  it("shows paid per item and the line total for several items", async () => {
    serve(1001, [
      purchase({
        quantity: 2,
        unit_price_cents: 279,
        amount_cents: 558,
        net_cents: 418,
        shelf_price_cents: 279,
        price_per_size_cents: 279,
      }),
    ]);
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(cell(wrapper, 0, "Shelf price")).toBe("€ 2,79");
    expect(cell(wrapper, 0, "Paid after bonus")).toBe("€ 2,09 (€ 4,18 in total)");
  });

  it("labels the tooltip with shelf price and paid after bonus", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    const tip = tooltip(wrapper, 3);
    expect(tip).toContain("17 Nov 2026");
    expect(tip).toContain("Size: 1 l");
    expect(tip).toContain("Shelf price: € 1,29 · € 1,29/l");
    expect(tip).toContain("Paid after bonus: € 1,29");
  });

  it("charts the price per kg or litre when the size allows, and per item on request", async () => {
    const wrapper = await mountAt("/products/1002?scope=me");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per kg");
    expect(series(wrapper, "Shelf price").data).toEqual([11.98, 11.98, 11.98]);
    expect(series(wrapper, "Paid after bonus").data).toEqual([9.98, 9.98, 11.98]);
    await wrapper.find('[data-test="basis-size"]').trigger("click");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per item");
    expect(series(wrapper, "Shelf price").data).toEqual([5.99, 5.99, 5.99]);
  });

  it("marks bonus purchases but not a receipt-wide discount", async () => {
    serve(1001, [
      purchase({ amount_cents: 129, net_cents: 120, shelf_price_cents: 129, price_per_size_cents: 129 }),
    ]);
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(tableRows(wrapper)[0].text()).not.toContain("Bonus");
    expect(cell(wrapper, 0, "Paid after bonus")).toBe("€ 1,20");

    const bonus = await mountAt("/products/1002?scope=me");
    const rows = tableRows(bonus);
    expect(rows[0].text()).not.toContain("Bonus");
    expect(rows[1].text()).toContain("Bonus");
    expect(rows[2].text()).toContain("Bonus");
    expect(series(bonus, "Bonus").data).toEqual([11.98, 11.98, null]);
  });

  it("draws shelf price, paid and bonus in different token colors", async () => {
    const wrapper = await mountAt("/products/1002?scope=me");
    const colors = ["Shelf price", "Paid after bonus", "Bonus"].map((n) => series(wrapper, n).itemStyle.color);
    for (const color of colors) expect(color).toMatch(/^var\(--color-/);
    expect(new Set(colors).size).toBe(3);
  });

  it("prices a weighed product per kg and per its own sales unit", async () => {
    serve(2001, [BROCCOLI]);
    const wrapper = await mountAt("/products/2001?scope=me");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per kg");
    expect(series(wrapper, "Shelf price").data).toEqual([3.78]);
    expect(cell(wrapper, 0, "Quantity or weight")).toBe("0.799 kg");
    expect(cell(wrapper, 0, "Shelf price")).toBe("€ 1,89 per 500 g · € 3,78/kg");
    expect(cell(wrapper, 0, "Paid after bonus")).toBe("€ 1,89 per 500 g · € 3,78/kg (€ 3,02 in total)");
    await wrapper.find('[data-test="basis-size"]').trigger("click");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per 500 g");
    expect(series(wrapper, "Shelf price").data).toEqual([1.89]);
    expect(wrapper.find('[data-test="basis-size"]').text()).toBe("Per 500 g");
  });

  it("charts only purchases in the labelled sales unit", async () => {
    const perKg = {
      ...BROCCOLI,
      purchased_at: "2026-10-01T10:00:00Z",
      sales_unit_size: "per kg",
      price_per_size_cents: 378,
    };
    const counted = purchase({
      purchased_at: "2026-10-15T10:00:00Z",
      amount_cents: 99,
      net_cents: 99,
      sales_unit_size: "los per 500 g",
      shelf_price_cents: 99,
      price_per_size_cents: 99,
    });
    serve(2001, [perKg, counted, { ...BROCCOLI, purchased_at: "2026-11-01T10:00:00Z" }]);
    const wrapper = await mountAt("/products/2001?scope=me");
    expect(series(wrapper, "Shelf price").data).toEqual([3.78, null, 3.78]);
    expect(wrapper.find('[data-test="chart-hidden"]').text()).toBe(
      "1 purchase is not in the chart: its price is for another unit.",
    );
    await wrapper.find('[data-test="basis-size"]').trigger("click");
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per 500 g");
    expect(series(wrapper, "Shelf price").data).toEqual([null, null, 1.89]);
    expect(series(wrapper, "Paid after bonus").data).toEqual([null, null, 1.89]);
    expect(wrapper.find('[data-test="chart-hidden"]').text()).toBe(
      "2 purchases are not in the chart: their price is for another unit.",
    );
  });

  it("draws bonus markers that do not hide on busy charts", async () => {
    const wrapper = await mountAt("/products/1002?scope=me");
    expect(series(wrapper, "Bonus").type).toBe("scatter");
    expect(series(wrapper, "Shelf price").showAllSymbol).toBe(true);
    expect(series(wrapper, "Paid after bonus").showAllSymbol).toBe(true);
  });

  it("prices a weighed product without a weight size per kg only", async () => {
    serve(2001, [{ ...BROCCOLI, sales_unit_size: "per stuk", price_per_size_cents: null }]);
    const wrapper = await mountAt("/products/2001?scope=me");
    expect(wrapper.find('[data-test="basis-size"]').exists()).toBe(false);
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per kg");
    expect(cell(wrapper, 0, "Shelf price")).toBe("€ 3,78/kg");
    expect(cell(wrapper, 0, "Paid after bonus")).toBe("€ 3,78/kg (€ 3,02 in total)");
  });

  it("shows when the pack size changed", async () => {
    const at = (day: number) => `2026-10-${String(day).padStart(2, "0")}T10:00:00Z`;
    const pack = (day: number, size: string, perKg: number) =>
      purchase({
        purchased_at: at(day),
        amount_cents: 199,
        net_cents: 199,
        sales_unit_size: size,
        shelf_price_cents: 199,
        price_per_size_cents: 199,
        price_per_unit_cents: perKg,
        price_unit: "kg",
      });
    const unknown = { ...pack(10, "500 g", 398), sales_unit_size: null, price_per_unit_cents: null, price_unit: null };
    serve(1002, [pack(1, "500 g", 398), pack(8, "500 g", 398), unknown, pack(15, "450 g", 442)]);
    const wrapper = await mountAt("/products/1002?scope=me");
    expect(cell(wrapper, 0, "Size")).toBe("450 g");
    expect(cell(wrapper, 2, "Size")).toBe("500 g");
    const marks = series(wrapper, "Shelf price").markLine.data;
    expect(marks).toEqual([expect.objectContaining({ xAxis: 3, label: expect.objectContaining({ formatter: "450 g" }) })]);
  });

  it("offers no basis switch for products without a weight or volume", async () => {
    const wrapper = await mountAt("/products/3001?scope=me");
    expect(wrapper.find('[data-test="basis-size"]').exists()).toBe(false);
    expect(chartOption(wrapper).yAxis.name).toBe("Shelf price per item");
  });

  it("shows an empty state when the scope has no purchases", async () => {
    server.use(
      http.get("/api/products/1001", () =>
        HttpResponse.json({ product: products[0], purchases: [] }),
      ),
    );
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find("table").exists()).toBe(false);
    expect(wrapper.text()).toContain("You haven't bought this yet");
    const ah = wrapper.find('[data-test="ah-link"]');
    expect(ah.attributes("href")).toBe("https://www.ah.nl/producten/product/wi1001");
    expect(ah.attributes("target")).toBe("_blank");
    expect(ah.attributes("rel")).toBe("noopener noreferrer");
    expect(wrapper.findComponent(EChart).exists()).toBe(false);
  });

  it("shows a message when the product cannot be loaded", async () => {
    const wrapper = await mountAt("/products/9999?scope=me");
    expect(wrapper.text()).toContain("Could not load this product");
  });
});

const MILK_FACTS = productExtras[1001].facts!;

function serveDetail(patch: Partial<ProductDetail>, webshopId = 1001) {
  const product = products.find((p) => p.webshop_id === webshopId)!;
  const detail: ProductDetail = {
    product,
    purchases: [purchase({ amount_cents: 129, net_cents: 129, shelf_price_cents: 129 })],
    facts: null,
    today: null,
    personal_offer: null,
    ...patch,
  };
  server.use(http.get(`/api/products/${webshopId}`, () => HttpResponse.json(detail)));
}

describe("ProductPage facts", () => {
  it("shows AH's facts and today's price", async () => {
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="nutri-score"]').text()).toBe("Nutri-Score A");
    expect(wrapper.findAll('[data-test="flag"]').map((f) => f.text())).toEqual(["Vegetarian", "Gluten free"]);
    expect(wrapper.find('[data-test="today-price"]').text()).toMatch(/20 Nov.*€ 1,29.*€ 1,29\/l/);
    const nutrition = wrapper.find('[data-test="nutrition"]');
    expect(nutrition.find("h3").text()).toBe("Nutrition per 100 ml");
    const rows = nutrition.findAll("tbody tr").map((r) => [r.find("th").text(), r.find("td").text()]);
    expect(rows.slice(0, 3)).toEqual([
      ["Energy", "195 kJ (46 kcal)"],
      ["Fat", "1.5 g"],
      ["of which saturated", "1 g"],
    ]);
    expect(rows.at(-1)).toEqual(["Salt", "0.1 g"]);
    expect(wrapper.find('[data-test="ingredients"]').text()).toContain("Halfvolle MELK.");
    expect(wrapper.find('[data-test="ingredients-toggle"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="allergens"]').text()).toContain("Contains: Melk");
    expect(wrapper.find('[data-test="allergens"]').text()).not.toContain("May contain");
    expect(wrapper.find('[data-test="detail-netContents"]').text()).toBe("1000 ml");
    expect(wrapper.find('[data-test="detail-storage"]').text()).toBe("Gekoeld bewaren, max. 7°C.");
    expect(wrapper.find('[data-test="detail-origin"]').text()).toBe("Nederland");
    expect(wrapper.find('[data-test="detail-ean"]').text()).toBe("08710400000000");
    expect(wrapper.find('[data-test="availability"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="estimated-badge"]').exists()).toBe(false);
  });

  it("hides every fact AH did not give", async () => {
    const wrapper = await mountAt("/products/1002?scope=me");
    for (const name of ["product-facts", "product-labels", "today-price", "today-offer", "personal-offer"]) {
      expect(wrapper.find(`[data-test="${name}"]`).exists()).toBe(false);
    }
    expect(wrapper.find("h1").text()).toBe("AH Jonge kaas");
  });

  it("hides empty sections of the facts", async () => {
    serveDetail({
      facts: {
        ...MILK_FACTS,
        nutri_score: null,
        nutrients: [],
        ingredients: null,
        allergens_contains: [],
        flags: [],
        storage: [],
        origin: [],
        gtin: null,
        net_contents: [{ amount: 1, unit: "piece" }],
      },
    });
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="product-labels"]').exists()).toBe(false);
    for (const name of ["nutrition", "ingredients", "allergens", "detail-storage", "detail-ean"]) {
      expect(wrapper.find(`[data-test="${name}"]`).exists()).toBe(false);
    }
    expect(wrapper.find('[data-test="detail-netContents"]').text()).toBe("1 piece");
  });

  it("collapses long ingredients behind show more", async () => {
    const long = "water, " + "suiker, zout, aroma, ".repeat(12) + "citroenzuur";
    serveDetail({ facts: { ...MILK_FACTS, ingredients: long } });
    const wrapper = await mountAt("/products/1001?scope=me");
    const toggle = wrapper.find('[data-test="ingredients-toggle"]');
    expect(toggle.text()).toBe("Show more");
    expect(toggle.attributes("aria-expanded")).toBe("false");
    await toggle.trigger("click");
    expect(wrapper.find("#product-ingredients").text()).toBe(long);
    expect(toggle.text()).toBe("Show less");
    expect(toggle.attributes("aria-expanded")).toBe("true");
  });

  it("shows offers for everyone and the AH price with its date", async () => {
    const today = { ...productExtras[1001].today!, unit_price_cents: null, unit_price_unit: null };
    serveDetail({ facts: MILK_FACTS, today: { ...today, now_cents: 99, offer: "25% korting" } });
    let wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="today-price"]').text()).toMatch(/20 Nov.*€ 1,29$/);
    expect(wrapper.find('[data-test="today-offer"]').text()).toMatch(/€ 0,99.*25% korting/);

    serveDetail({
      facts: MILK_FACTS,
      today: { ...today, now_cents: 99, offer: null },
      personal_offer: { observed_at: "2026-11-20T06:00:00Z", now_cents: null, description: "10% korting" },
    });
    wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="today-offer"]').text()).toMatch(/€ 0,99$/);
    expect(wrapper.find('[data-test="personal-offer"]').text()).toMatch(/10% korting$/);

    serveDetail({ facts: MILK_FACTS, today: { ...today, was_cents: null, now_cents: 129, offer: null } });
    wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="today-price"]').text()).toMatch(/20 Nov.*€ 1,29$/);
    expect(wrapper.find('[data-test="today-offer"]').exists()).toBe(false);
  });

  it("shows no fix link for a category the user fixed", async () => {
    serveDetail({ product: { ...products[0], category_estimated: false, estimated_from: null } });
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="estimated-badge"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="fix-category"]').exists()).toBe(false);
  });

  it("labels a delisted product and hides its last AH price", async () => {
    serveDetail({
      facts: {
        ...MILK_FACTS,
        availability: "delisted",
        allergens_may_contain: ["Noten"],
        nutrients: [{ code: "VITC-", name: "Vitamine C", value: "12 mg" }],
      },
      today: { ...productExtras[1001].today!, now_cents: 99, offer: "25% korting", unit_price_cents: null, unit_price_unit: null },
      personal_offer: { observed_at: "2026-11-20T06:00:00Z", now_cents: 116, description: "10% korting" },
    });
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="availability"]').text()).toBe("No longer sold");
    expect(wrapper.find('[data-test="today-price"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="today-offer"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="personal-offer"]').text()).toMatch(/€ 1,16.*10% korting/);
    expect(wrapper.find('[data-test="allergens"]').text()).toContain("May contain: Noten");
    // A nutrient without an English name keeps AH's name.
    expect(wrapper.find('[data-test="nutrition"] tbody th').text()).toBe("Vitamine C");
  });

  it("shows another availability label as AH wrote it", async () => {
    serveDetail({ facts: { ...MILK_FACTS, availability: "other", availability_label: "Tijdelijk uitverkocht" } });
    const wrapper = await mountAt("/products/1001?scope=me");
    expect(wrapper.find('[data-test="availability"]').text()).toBe("Tijdelijk uitverkocht");
  });

  it("marks an estimated category and links to its fix", async () => {
    const milk = products[0];
    serveDetail({ product: { ...milk, category_estimated: true, estimated_from: "AH Halfvolle melk 2 l" } });
    const wrapper = await mountAt("/products/1001?scope=me");
    const badge = wrapper.find('[data-test="category-path"] [data-test="estimated-badge"]');
    expect(badge.text()).toBe("estimated");
    expect(badge.attributes("title")).toBe("Estimated from AH Halfvolle melk 2 l");
    expect(wrapper.find('[data-test="fix-category"]').attributes("href")).toBe(`/categories?fix=${milk.hq_id}`);
  });
});
