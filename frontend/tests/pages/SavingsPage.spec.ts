import { afterEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type Router } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { DEFAULT_CATALOGUE } from "../../src/mocks/alternatives";
import type { MockDb } from "../../src/mocks/db";
import type { CheaperList, OfferedProduct } from "../../src/api/types";
import { i18n } from "../../src/i18n";
import { formatPeriod } from "../../src/lib/format";
import { periodFor, todayAmsterdam } from "../../src/lib/periods";
import { routes } from "../../src/router";
import SavingsPage from "../../src/pages/SavingsPage.vue";

let mounted: VueWrapper | null = null;
let router: Router;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

function serve(change: (db: MockDb) => void = () => {}): MockDb {
  const db = makeDb(fixtures);
  change(db);
  server.use(...handlers(db));
  return db;
}

async function mountAt(path = "/products/savings") {
  router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  mounted = mount(SavingsPage, { attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

const offered = (webshop_id: number, title: string): OfferedProduct => ({
  webshop_id,
  title,
  brand: null,
  sales_unit_size: "1 l",
  image_url: null,
  nutri_score: null,
  shelf_cents: null,
  unit_price_cents: 129,
  unit_price_unit: "l",
  price_seen_at: "2026-11-21T12:00:00Z",
});

describe("SavingsPage", () => {
  it("names the size and age of the AH range", async () => {
    serve();
    const wrapper = await mountAt();
    expect(wrapper.find('[data-test="catalogue-status"]').text()).toMatch(/46,012.*21 Nov/);
  });

  it.each([
    [{ ...DEFAULT_CATALOGUE, enabled: false }, "not loaded on this server"],
    [{ ...DEFAULT_CATALOGUE, products: 0, crawl: null }, "not loaded yet"],
    [
      { ...DEFAULT_CATALOGUE, crawl: { ...DEFAULT_CATALOGUE.crawl!, finished_at: null, categories_left: 40 } },
      "Updating now.",
    ],
  ])("explains the state of the AH range", async (catalogue, text) => {
    serve((db) => {
      db.catalogue = catalogue;
    });
    const wrapper = await mountAt();
    expect(wrapper.find('[data-test="catalogue-status"]').text()).toContain(text);
  });

  it("lists regular products with up to three cheaper alternatives and the yearly saving", async () => {
    serve();
    const wrapper = await mountAt();
    const items = wrapper.findAll('[data-test="alt-item"]');
    expect(items.length).toBeGreaterThan(0);
    const cheese = items[0];
    expect(cheese.find('[data-test="product-link"]').text()).toBe("AH Jonge kaas");
    expect(cheese.find('[data-test="product-link"]').attributes("href")).toBe("/products/1002?scope=me");
    expect(cheese.text()).toContain("you pay € 11,98 per kg");
    const alts = cheese.findAll('[data-test="alternative"]');
    expect(alts.length).toBeGreaterThan(0);
    expect(alts.length).toBeLessThanOrEqual(3);
    expect(alts[0].text()).toContain("AH Basic Jonge kaas");
    expect(alts[0].text()).toContain("€ 8,39 per kg");
    expect(alts[0].text()).toContain("save € 11 a year");
    expect(wrapper.find('[data-test="alt-window"]').text()).toContain("Based on what you bought");
  });

  it("links every alternative to its product page, and marks known ones with a badge", async () => {
    serve();
    const list: CheaperList = {
      items: [
        {
          product: offered(1001, "AH Halfvolle melk"),
          basis: "l",
          price_cents: 129,
          yearly_amount: 100,
          yearly_spend_cents: 12900,
          category: "Melk",
          alternatives: [
            { product: offered(5001, "Melkan"), known: false, price_cents: 99, yearly_saving_cents: 3000 },
            { product: offered(1009, "AH Basic melk"), known: true, price_cents: 105, yearly_saving_cents: 2400 },
          ],
          others: [],
          others_total: 0,
        },
      ],
      total: 1,
      yearly_saving_cents: 3000,
      window_from: "2025-11-22",
      window_to: "2026-11-21",
    };
    server.use(http.get("/api/alternatives/cheaper", () => HttpResponse.json(list)));
    const wrapper = await mountAt();
    const [unknown, known] = wrapper.findAll('[data-test="alternative"]');
    expect(unknown.find('[data-test="ah-link"]').exists()).toBe(false);
    expect(unknown.find('[data-test="product-link"]').attributes("href")).toBe("/products/5001?scope=me");
    expect(unknown.find('[data-test="known"]').exists()).toBe(false);
    expect(known.find('[data-test="known"]').text()).toBe("You've bought this");
    expect(known.find('[data-test="product-link"]').attributes("href")).toBe("/products/1009?scope=me");
    expect(known.text()).toContain("€ 1,05 per litre");
  });

  it("shows healthier alternatives with Nutri-Scores, and fewer when they may not cost more", async () => {
    serve();
    const wrapper = await mountAt();
    await wrapper.find('[data-test="view-healthier"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.view).toBe("healthier");
    const bananas = wrapper.findAll('[data-test="alt-item"]')[0];
    expect(bananas.find('[data-test="nutri-score"]').text()).toContain("Nutri-Score D");
    const alts = bananas.findAll('[data-test="alternative"]');
    expect(alts).toHaveLength(2);
    expect(alts[0].text()).toContain("2 grades better");
    expect(alts[0].text()).toContain("3% cheaper");
    expect(alts[1].text()).toContain("1 grade better");
    expect(alts[1].text()).toContain("6% dearer");

    await wrapper.find('[data-test="tolerance"]').setValue("0");
    await settled();
    expect(wrapper.findAll('[data-test="alt-item"]')[0].findAll('[data-test="alternative"]')).toHaveLength(1);
  });

  it("puts the rest of the category in a closed section, also for a product without a match", async () => {
    serve();
    const alt = (id: number, title: string, saving: number) => ({
      product: offered(id, title),
      known: false,
      price_cents: 99,
      yearly_saving_cents: saving,
    });
    const list: CheaperList = {
      items: [
        {
          product: offered(1001, "AH Sweet cherry cherrytomaten"),
          basis: "kg",
          price_cents: 1600,
          yearly_amount: 4,
          yearly_spend_cents: 6400,
          category: "Tomaten",
          alternatives: [alt(5001, "AH Cherrytomaten", 1600)],
          others: [alt(5002, "AH Tomaten", 4800), alt(5003, "AH Trostomaten", 4400)],
          others_total: 12,
        },
        {
          product: offered(1002, "AH Franse gruyère geraspt"),
          basis: "kg",
          price_cents: 3000,
          yearly_amount: 1,
          yearly_spend_cents: 3000,
          category: null,
          alternatives: [],
          others: [alt(5004, "AH Emmentaler geraspte kaas", 1500)],
          others_total: 1,
        },
      ],
      total: 2,
      yearly_saving_cents: 1600,
      window_from: "2025-11-22",
      window_to: "2026-11-21",
    };
    server.use(http.get("/api/alternatives/cheaper", () => HttpResponse.json(list)));
    const wrapper = await mountAt();

    expect(wrapper.find('[data-test="alt-headline"]').text()).toMatch(/saves up to € 16\b/);
    const [tomatoes, gruyere] = wrapper.findAll('[data-test="alt-item"]');
    expect(tomatoes.findAll('[data-test="alternative"]').map((a) => a.find('[data-test="product-link"]').text())).toEqual([
      "AH Cherrytomaten",
    ]);
    const others = tomatoes.find<HTMLDetailsElement>('[data-test="alt-others"]');
    expect(others.element.open).toBe(false);
    expect(others.find("summary").text()).toMatch(/\b12\b.*Tomaten/);
    expect(others.findAll('[data-test="other"]')).toHaveLength(2);
    expect(others.find('[data-test="other"]').text()).toContain("save € 48 a year");
    expect(others.text()).toContain("The 2 best are shown.");
    expect(others.find('[data-test="hide"]').exists()).toBe(false);

    expect(gruyere.findAll('[data-test="alternative"]')).toHaveLength(0);
    expect(gruyere.find('[data-test="none-of-kind"]').text()).toContain("clearly cheaper");
    expect(gruyere.find('[data-test="alt-others"] summary').text()).toMatch(/^1 other product\b/);
  });

  it("hides a suggestion with ×, offers Undo, and shows it again from the hidden list", async () => {
    const db = serve();
    let wrapper = await mountAt();
    expect(wrapper.find('[data-test="hidden-link"]').exists()).toBe(false);
    const cheese = () => wrapper.findAll('[data-test="alt-item"]')[0];
    const first = cheese().findAll('[data-test="alternative"]')[0];
    expect(first.text()).toContain("AH Basic Jonge kaas");
    expect(first.find('[data-test="hide"]').attributes("aria-label")).toBe("Hide this suggestion: AH Basic Jonge kaas");

    await first.find('[data-test="hide"]').trigger("click");
    await settled();

    expect(db.hiddenAlternatives).toHaveLength(1);
    const undo = cheese().find('[data-test="hidden-undo"]');
    expect(undo.text()).toContain("AH Basic Jonge kaas won't be suggested again.");
    expect(wrapper.find('[data-test="hidden-link"]').text()).toBe("Hidden suggestions (1)");

    await undo.find('[data-test="undo"]').trigger("click");
    await settled();

    expect(db.hiddenAlternatives).toHaveLength(0);
    expect(cheese().find('[data-test="hidden-undo"]').exists()).toBe(false);
    expect(cheese().findAll('[data-test="alternative"]')[0].text()).toContain("AH Basic Jonge kaas");
    expect(wrapper.find('[data-test="hidden-link"]').exists()).toBe(false);

    // Hidden after a reload, the suggestion is gone until it is shown again from the list.
    await cheese().findAll('[data-test="alternative"]')[0].find('[data-test="hide"]').trigger("click");
    await settled();
    mounted?.unmount();
    wrapper = await mountAt();
    expect(cheese().text()).not.toContain("AH Basic Jonge kaas");
    await wrapper.find('[data-test="hidden-link"]').trigger("click");
    await settled();
    const row = document.querySelector<HTMLElement>('[data-test="hidden-item"]');
    expect(row?.textContent).toContain("AH Basic Jonge kaas");
    expect(row?.textContent).toContain("instead of AH Jonge kaas");
    row?.querySelector<HTMLButtonElement>('[data-test="show-again"]')?.click();
    await settled();

    expect(db.hiddenAlternatives).toHaveLength(0);
    expect(cheese().text()).toContain("AH Basic Jonge kaas");
  });

  it("announces a hide and an undo, with a 44px button and a focus outline", async () => {
    serve();
    const wrapper = await mountAt();
    const button = wrapper.find('[data-test="hide"]');
    expect(button.classes()).toContain("size-11");
    expect(button.classes()).toContain("focus-visible:outline-2");
    const live = wrapper.find('[data-test="live-region"]');
    expect(live.attributes("role")).toBe("status");
    expect(live.text()).toBe("");

    await button.trigger("click");
    await settled();
    expect(live.text()).toContain("AH Basic Jonge kaas");
    expect(live.text()).toContain("hidden");

    await wrapper.find('[data-test="undo"]').trigger("click");
    await settled();
    expect(live.text()).toContain("AH Basic Jonge kaas");
    expect(live.text()).toContain("suggested again");
  });

  it("closes the hidden list when its last suggestion is shown again", async () => {
    serve();
    const wrapper = await mountAt();
    await wrapper.find('[data-test="hide"]').trigger("click");
    await settled();
    await wrapper.find('[data-test="hidden-link"]').trigger("click");
    await settled();
    expect(document.querySelector('[data-test="hidden-list"]')).not.toBeNull();

    document.querySelector<HTMLButtonElement>('[data-test="show-again"]')?.click();
    await settled();

    expect(document.querySelector('[data-test="hidden-list"]')).toBeNull();
  });

  it("says the same kind is being looked up while AH's list is pending", async () => {
    serve();
    server.use(
      http.get("/api/alternatives/cheaper", () =>
        HttpResponse.json({
          items: [
            {
              product: offered(1, "Hellmann's Mayo"),
              basis: "l",
              price_cents: 400,
              yearly_amount: 3,
              yearly_spend_cents: 1200,
              category: "Mayonaise",
              alternatives: [],
              others: [],
              others_total: 0,
              similar_pending: true,
            },
          ],
          total: 1,
          yearly_saving_cents: 0,
          window_from: "2025-11-22",
          window_to: "2026-11-21",
        }),
      ),
    );
    const wrapper = await mountAt();
    expect(wrapper.find('[data-test="none-of-kind"]').text()).toContain("Check back soon");
  });

  it("says when hiding fails", async () => {
    serve();
    server.use(http.put("/api/alternatives/hidden/:a/:b", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountAt();
    await wrapper.find('[data-test="hide"]').trigger("click");
    await settled();
    expect(wrapper.text()).toContain("Could not change the suggestion");
    expect(wrapper.find('[data-test="hidden-undo"]').exists()).toBe(false);
  });

  it("says when there is nothing to suggest", async () => {
    serve((db) => {
      db.lines = [];
    });
    const wrapper = await mountAt();
    expect(wrapper.text()).toContain("No clearly cheaper alternatives found.");
  });

  it("explains a failed load", async () => {
    serve();
    server.use(http.get("/api/alternatives/cheaper", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountAt();
    expect(wrapper.text()).toContain("Could not load the alternatives");
  });

  it("keeps the household on the tabs", async () => {
    serve();
    const wrapper = await mountAt("/products/savings?scope=me");
    expect(wrapper.find('[data-test="tab-all"]').attributes("href")).toBe("/products?scope=me");
    expect(wrapper.find('[data-test="tab-savings"]').attributes("aria-current")).toBe("page");
  });
});

describe("what it would cost now", () => {
  it("prices a month's shopping at today's prices, with coverage and what is left out", async () => {
    serve();
    const wrapper = await mountAt("/products/savings?period=month&date=2026-11-21");
    expect(wrapper.find('[data-test="basket-period"]').text()).toBe("November 2026");
    expect(wrapper.find('[data-test="basket-totals"]').text()).toContain("€ 16,42");
    expect(wrapper.find('[data-test="basket-now"]').text()).toBe("€ 17,74");
    expect(wrapper.find('[data-test="basket-difference"]').text()).toBe("+€ 1,32");
    expect(wrapper.find('[data-test="basket-coverage"]').text()).toContain("Covers 58% of what you spent.");
    expect(wrapper.find('[data-test="basket-coverage"]').text()).toContain("€ 11,98 is not counted");
    expect(wrapper.findAll('[data-test="basket-lines"] li')).toHaveLength(5);
    const uncovered = wrapper.find('[data-test="basket-uncovered"]');
    expect(uncovered.find("summary").text()).toBe("1 product not counted");
    expect(uncovered.text()).toContain("AH Jonge kaas");
    expect(uncovered.text()).toContain("No price today");
  });

  it("starts at the current month and cannot go past it", async () => {
    serve();
    const wrapper = await mountAt();
    expect(wrapper.find('[data-test="basket-period"]').text()).toBe(formatPeriod(periodFor("month", todayAmsterdam())));
    expect(wrapper.find('[data-test="basket-next"]').attributes("disabled")).toBeDefined();
  });

  it("switches to the year and back a period", async () => {
    serve();
    const wrapper = await mountAt("/products/savings?period=month&date=2026-11-21");
    await wrapper.find('[data-test="basket-year"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.period).toBe("year");
    expect(wrapper.find('[data-test="basket-period"]').text()).toBe("2026");
    expect(wrapper.find('[data-test="basket-now"]').text()).toBe("€ 26,01");

    await wrapper.find('[data-test="basket-prev"]').trigger("click");
    await settled();
    expect(wrapper.find('[data-test="basket-period"]').text()).toBe("2025");
    expect(wrapper.find('[data-test="basket-next"]').attributes("disabled")).toBeUndefined();
  });

  it("says when a period has no shopping", async () => {
    serve();
    const wrapper = await mountAt("/products/savings?period=month&date=2020-03-01");
    expect(wrapper.find('[data-test="basket-period"]').text()).toBe("March 2020");
    expect(wrapper.find('[data-test="basket-empty"]').text()).toContain("No shopping");
  });

  it("explains a failed load", async () => {
    serve();
    server.use(http.get("/api/basket-now", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountAt();
    expect(wrapper.text()).toContain("Could not work out today's prices");
  });
});
