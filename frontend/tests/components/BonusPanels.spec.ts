import { describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { DEFAULT_OFFERS } from "../../src/mocks/bonus";
import type { MockDb } from "../../src/mocks/db";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import SavedPanel from "../../src/components/savings/SavedPanel.vue";
import StapleOffersPanel from "../../src/components/savings/StapleOffersPanel.vue";
import InsightsPage from "../../src/pages/InsightsPage.vue";
import OverviewPage from "../../src/pages/OverviewPage.vue";

const HOUSEHOLD = `household:${HOUSEHOLD_ID}`;
const NOVEMBER = { from: "2026-11-01", to: "2026-11-30", periodLabel: "November 2026" };
const DETAILS = { path: "/products/bonus", query: { scope: "me" } };

function serve(change: (db: MockDb) => void) {
  const db = makeDb(fixtures);
  change(db);
  server.use(...handlers(db));
}

async function mountWith(component: object, props: Record<string, unknown>) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/");
  await router.isReady();
  const wrapper = mount(component, { props, global: { plugins: [router, i18n] } });
  await settled();
  return wrapper;
}

const texts = (w: VueWrapper, test: string) => w.findAll(`[data-test="${test}"]`).map((x) => x.text());

describe("SavedPanel", () => {
  it("shows what discounts saved in the period, split by kind, with a link to the details", async () => {
    const wrapper = await mountWith(SavedPanel, { scope: "me", detailsTo: DETAILS, ...NOVEMBER });
    expect(wrapper.find('[data-test="saved-total"]').text()).toBe("€ 2,10");
    expect(wrapper.text()).toContain("In November 2026 · 7% off what you would have paid");
    const kinds = texts(wrapper, "saved-kind");
    expect(kinds).toHaveLength(2);
    expect(kinds[0]).toContain("Bonus");
    expect(kinds[0]).toContain("€ 1,50");
    expect(kinds[1]).toContain("Premium and personal offers");
    expect(kinds[1]).toContain("€ 0,60");
    expect(wrapper.find('[data-test="saved-last-year"]').text()).toContain("last year");
    expect(wrapper.find('[data-test="saved-last-year"]').text()).not.toContain("€");
    const details = wrapper.findAll("a").find((a) => a.text().includes("Details"));
    expect(details?.attributes("href")).toBe("/products/bonus?scope=me");
  });

  it("counts every member of a household", async () => {
    const wrapper = await mountWith(SavedPanel, { scope: HOUSEHOLD, detailsTo: DETAILS, ...NOVEMBER });
    expect(wrapper.find('[data-test="saved-total"]').text()).toBe("€ 4,08");
    const kinds = texts(wrapper, "saved-kind").join(" | ");
    expect(kinds).toContain("Bonus Box");
    expect(kinds).toContain("Off the whole receipt");
  });

  it("says so when nothing was saved, and names last year's savings", async () => {
    serve((db) => {
      db.extraDiscounts = [{ user_id: fixtures.viewer!, at: "2025-09-10T10:00:00Z", kind: "bonus", amount_cents: -315 }];
    });
    const wrapper = await mountWith(SavedPanel, {
      scope: "me",
      detailsTo: DETAILS,
      from: "2026-09-01",
      to: "2026-09-30",
      periodLabel: "September 2026",
    });
    expect(wrapper.find('[data-test="saved-total"]').text()).toBe("€ 0,00");
    expect(wrapper.find('[data-test="saved-empty"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="saved-kind"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="saved-last-year"]').text()).toContain("€ 3,15");
  });
});

describe("StapleOffersPanel", () => {
  it("lists the offers on regular products, biggest first, linking to their pages", async () => {
    const wrapper = await mountWith(StapleOffersPanel, { scope: "me", compact: true, moreTo: "/products/bonus#offers" });
    const offers = wrapper.findAll('[data-test="offer"]');
    expect(offers.map((o) => o.find('[data-test="offer-link"]').text())).toEqual([
      "AH Jonge kaas",
      "Coca-Cola fles",
      "AH Bananen",
    ]);
    expect(offers[0].text()).toContain("25% korting");
    expect(offers[0].text()).toContain("now € 4,49");
    expect(offers[0].find('[data-test="offer-kind"]').text()).toBe("Bonus");
    expect(offers[1].text()).toContain("2 voor 3.00");
    expect(offers[1].text()).toContain("25% off");
    expect(offers[2].find('[data-test="offer-kind"]').text()).toBe("Premium");
    expect(offers[0].find('[data-test="offer-link"]').attributes("href")).toBe("/products/1002?scope=me");
    const all = wrapper.findAll("a").find((a) => a.text().includes("All offers"));
    expect(all?.attributes("href")).toBe("/products/bonus#offers");
  });

  it("shows at most five on the overview", async () => {
    serve((db) => {
      const offer = DEFAULT_OFFERS[1002];
      db.offers = Object.fromEntries([1001, 1002, 2001, 2002, 3001, 4001, 4002].map((id) => [id, offer]));
    });
    const wrapper = await mountWith(StapleOffersPanel, { scope: HOUSEHOLD, compact: true, moreTo: "/products/bonus#offers" });
    expect(wrapper.findAll('[data-test="offer"]')).toHaveLength(5);
    expect(wrapper.text()).toContain("All offers");
  });

  it("pages through all offers outside the overview", async () => {
    serve((db) => {
      const offer = DEFAULT_OFFERS[1002];
      db.offers = Object.fromEntries([1001, 1002, 2001, 2002, 3001, 4001, 4002].map((id) => [id, offer]));
    });
    const wrapper = await mountWith(StapleOffersPanel, { scope: HOUSEHOLD });
    expect(wrapper.findAll('[data-test="offer"]')).toHaveLength(7);
    expect(wrapper.find('[data-test="offers-more"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("bought on 5 days in the last year");
    expect(wrapper.text()).not.toContain("All offers");
  });

  it("says when no regular product is on offer", async () => {
    serve((db) => {
      db.offers = {};
    });
    const wrapper = await mountWith(StapleOffersPanel, { scope: "me", compact: true, moreTo: "/products/bonus#offers" });
    expect(wrapper.find('[data-test="offers-empty"]').text()).toBe(
      "None of the products you buy regularly is on offer right now.",
    );
    expect(wrapper.text()).not.toContain("All offers");
  });

  it("says offers come once products are bought a few times", async () => {
    serve((db) => {
      db.lines = [];
    });
    const wrapper = await mountWith(StapleOffersPanel, { scope: "me", compact: true });
    expect(wrapper.find('[data-test="offers-empty"]').text()).toContain("Once you have bought products a few times");
  });
});

describe("bonus cards on the overview and the insights page", () => {
  async function mountPage(page: object, path: string) {
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push(path);
    await router.isReady();
    const wrapper = mount(page, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
    await settled();
    return wrapper;
  }

  it("shows the offers on the overview, linking to the Bonus tab", async () => {
    const wrapper = await mountPage(OverviewPage, "/?period=month&date=2026-11-21");
    const offers = wrapper.find('[data-test="offers"]');
    expect(offers.findAll('[data-test="offer"]')).toHaveLength(3);
    const all = offers.findAll("a").find((a) => a.text().includes("All offers"));
    expect(all?.attributes("href")).toBe("/products/bonus?scope=me#offers");
    wrapper.unmount();
  });

  it("shows the savings on the insights page, linking to the Bonus tab for the period", async () => {
    const wrapper = await mountPage(InsightsPage, "/insights?period=month&date=2026-11-21");
    const saved = wrapper.find('[data-test="saved"]');
    expect(saved.find('[data-test="saved-total"]').text()).toBe("€ 2,10");
    const details = saved.findAll("a").find((a) => a.text().includes("Details"));
    expect(details?.attributes("href")).toBe("/products/bonus?scope=me&period=month&date=2026-11-01");
    wrapper.unmount();
  });
});
