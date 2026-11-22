import { afterEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import type { MockDb } from "../../src/mocks/db";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import BonusPage from "../../src/pages/BonusPage.vue";

let mounted: VueWrapper | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

function serve(change: (db: MockDb) => void) {
  const db = makeDb(fixtures);
  change(db);
  server.use(...handlers(db));
}

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  mounted = mount(BonusPage, { attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

const kindRow = (w: VueWrapper, label: string) => {
  const row = w.findAll('[data-test="detail-kind"]').find((r) => r.find("th").text().startsWith(label));
  if (!row) throw new Error(`no row "${label}"`);
  return row;
};

describe("BonusPage", () => {
  it("splits the period's savings by kind with counts, against last year", async () => {
    serve((db) => {
      db.extraDiscounts = [
        ...(db.extraDiscounts ?? []),
        { user_id: fixtures.viewer!, at: "2025-11-04T10:00:00Z", kind: "bonus", amount_cents: -80 },
      ];
    });
    const wrapper = await mountAt("/products/bonus?period=month&date=2026-11-21");
    expect(wrapper.find('[data-test="detail-total"]').text()).toBe("€ 2,10");
    expect(wrapper.findAll('[data-test="detail-kind"]')).toHaveLength(5);
    const bonus = kindRow(wrapper, "Bonus");
    expect(bonus.text()).toContain("2 discounts");
    expect(bonus.findAll("td").map((c) => c.text())).toEqual(["€ 1,50", "€ 0,80"]);
    expect(kindRow(wrapper, "Premium").text()).toContain("1 discount ·");
    expect(kindRow(wrapper, "Other discounts").findAll("td")[0].text()).toBe("€ 0,00");
    expect(wrapper.find('[data-test="detail-last-year"]').text()).toBe("€ 0,80");
  });

  it("lists the products that saved most, linking to their pages", async () => {
    const wrapper = await mountAt("/products/bonus?period=month&date=2026-11-21");
    const products = wrapper.findAll('[data-test="detail-product"]');
    expect(products.map((p) => p.find("[title]").text())).toEqual(["AH Jonge kaas", "Lays chips"]);
    expect(products[0].text()).toContain("€ 1,00");
    expect(products[0].text()).toContain("1 time on offer");
    expect(products[0].find("a").attributes("href")).toBe("/products/1002?scope=me");
  });

  it("follows the household and the period picked", async () => {
    const wrapper = await mountAt(`/products/bonus?scope=household:${HOUSEHOLD_ID}&period=range&from=2026-10-01&to=2026-11-30`);
    // October and November, both members: 250 Bonus, 196 Bonus Box, 60 Premium, 100 Mijn AH Miles.
    expect(wrapper.find('[data-test="detail-total"]').text()).toBe("€ 6,06");
    expect(kindRow(wrapper, "Bonus Box").findAll("td")[0].text()).toBe("€ 1,96");
  });

  it("says so when no product had a discount", async () => {
    const wrapper = await mountAt("/products/bonus?period=month&date=2026-09-15");
    expect(wrapper.find('[data-test="detail-total"]').text()).toBe("€ 0,00");
    expect(wrapper.find('[data-test="detail-no-products"]').exists()).toBe(true);
  });

  it("lists all current offers below, and marks its tab", async () => {
    const wrapper = await mountAt("/products/bonus");
    const offers = wrapper.find("#offers");
    expect(offers.findAll('[data-test="offer"]')).toHaveLength(3);
    expect(offers.text()).toContain("AH does not say until when an offer runs.");
    expect(offers.text()).toContain("bought on 3 days in the last year");
    expect(wrapper.find('[data-test="tab-bonus"]').attributes("aria-current")).toBe("page");
    expect(wrapper.find('[data-test="tab-savings"]').attributes("href")).toBe("/products/savings");
  });
});
