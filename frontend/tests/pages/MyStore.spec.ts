import { describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, USER_A } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import type { MockDb } from "../../src/mocks/db";
import { getCheaper } from "../../src/api/endpoints";
import { i18n } from "../../src/i18n";
import { formatDay } from "../../src/lib/format";
import { storeAddress } from "../../src/lib/stores";
import { routes } from "../../src/router";
import StorePanel from "../../src/components/settings/StorePanel.vue";
import ProductPage from "../../src/pages/ProductPage.vue";
import ProductsPage from "../../src/pages/ProductsPage.vue";
import SavingsPage from "../../src/pages/SavingsPage.vue";

const MARKTPLEIN = 1001;
const BREAD = 3001;

function serve(change: (db: MockDb) => void = () => {}): MockDb {
  const db = makeDb(fixtures);
  change(db);
  server.use(...handlers(db));
  return db;
}

async function mountAt(component: object, path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(component, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
  await settled();
  return { wrapper, router };
}

const chosen = (db: MockDb) => {
  db.myStores = { [USER_A]: MARKTPLEIN };
};

describe("storeAddress", () => {
  it("writes street, number and city, and falls back to the name", () => {
    const store = {
      id: 1,
      name: "Amsterdam Centrum",
      street: "Centrum",
      house_number: "30",
      house_number_extra: "02",
      postal_code: "3704HG",
      city: "Amsterdam",
    };
    expect(storeAddress(store)).toBe("Centrum 30-02, Amsterdam");
    expect(storeAddress({ ...store, street: null, house_number: null, city: null })).toBe("Amsterdam Centrum");
  });
});

describe("StorePanel", () => {
  it("shows a one-line hint, finds stores by postal code and picks one", async () => {
    const db = serve();
    const { wrapper } = await mountAt(StorePanel, "/settings");
    expect(wrapper.find('[data-test="store-hint"]').exists()).toBe(true);

    await wrapper.find('[data-test="store-search"]').setValue("1012 AB");
    await wrapper.find("form").trigger("submit");
    await settled();
    const results = wrapper.findAll('[data-test="store-result"]');
    expect(results.map((r) => r.text())).toEqual([
      expect.stringContaining("Marktplein 2, Amsterdam"),
      expect.stringContaining("Centrum 30-02, Amsterdam"),
      expect.stringContaining("Noord 232, Amsterdam"),
    ]);

    await results[0].find('[data-test="store-pick"]').trigger("click");
    await settled();
    expect(db.myStores?.[USER_A]).toBe(MARKTPLEIN);
    expect(wrapper.find('[data-test="my-store"]').text()).toContain("Amsterdam Marktplein");
    expect(wrapper.find('[data-test="store-hint"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="store-search"]').exists()).toBe(false);
  });

  it("changes and removes the store", async () => {
    const db = serve(chosen);
    const { wrapper } = await mountAt(StorePanel, "/settings");
    expect(wrapper.find('[data-test="my-store"]').text()).toContain("Marktplein 2, Amsterdam");

    await wrapper.find('[data-test="store-change"]').trigger("click");
    await wrapper.find('[data-test="store-search"]').setValue("Amsterdam");
    await wrapper.find("form").trigger("submit");
    await settled();
    await wrapper.findAll('[data-test="store-pick"]')[2].trigger("click");
    await settled();
    expect(db.myStores?.[USER_A]).toBe(8758);

    await wrapper.find('[data-test="store-clear"]').trigger("click");
    await settled();
    expect(db.myStores?.[USER_A]).toBeUndefined();
    expect(wrapper.find('[data-test="store-hint"]').exists()).toBe(true);
  });

  it("says when nothing was found or AH can't be reached", async () => {
    serve();
    const { wrapper } = await mountAt(StorePanel, "/settings");
    await wrapper.find('[data-test="store-search"]').setValue("Nergenshuizen");
    await wrapper.find("form").trigger("submit");
    await settled();
    expect(wrapper.find('[data-test="store-none"]').exists()).toBe(true);

    server.use(
      http.get("/api/store/search", () =>
        HttpResponse.json({ detail: "ah_unavailable", message: "AH down" }, { status: 503 }),
      ),
    );
    await wrapper.find("form").trigger("submit");
    await settled();
    expect(wrapper.find('[data-test="store-error"]').text()).toBe(i18n.global.t("errors.ah_unavailable"));
  });

  it("is hidden when the instance has it switched off", async () => {
    serve((db) => {
      db.storesAvailable = false;
    });
    const { wrapper } = await mountAt(StorePanel, "/settings");
    expect(wrapper.text()).toBe("");
  });
});

describe("the product page", () => {
  it("says the product is in the viewer's store, with the check date on hover", async () => {
    const db = serve((db) => {
      chosen(db);
      db.assortment = { [MARKTPLEIN]: { [BREAD]: true } };
    });
    const { wrapper } = await mountAt(ProductPage, `/products/${BREAD}`);
    const badge = wrapper.find('[data-test="in-store"]');
    expect(badge.text()).toContain("Marktplein 2, Amsterdam");
    expect(badge.attributes("title")).toContain("Amsterdam Marktplein");
    expect(badge.attributes("title")).toContain(formatDay(db.now));
  });

  it("says when the store does not carry it, and nothing without a store", async () => {
    serve((db) => {
      chosen(db);
      db.assortment = { [MARKTPLEIN]: { [BREAD]: false } };
    });
    const { wrapper } = await mountAt(ProductPage, `/products/${BREAD}`);
    expect(wrapper.find('[data-test="in-store"]').text()).toBe("Not in your store");

    serve();
    const bare = await mountAt(ProductPage, `/products/${BREAD}`);
    expect(bare.wrapper.find('[data-test="in-store"]').exists()).toBe(false);
  });
});

describe("the alternatives", () => {
  it("mark alternatives the store does not carry and put them after the others", async () => {
    serve();
    const [item] = (await getCheaper("me")).items;
    const [first, second] = item.alternatives.map((a) => a.product.webshop_id);
    serve((db) => {
      chosen(db);
      db.assortment = { [MARKTPLEIN]: { [first]: false, [second]: true } };
    });
    const { wrapper } = await mountAt(SavingsPage, "/products/savings");

    const shown = wrapper.findAll('[data-test="alternative"]').slice(0, 2);
    const ids = shown.map((li) => li.find('[data-test="product-link"]').attributes("href"));
    expect(ids).toEqual([expect.stringContaining(`/products/${second}`), expect.stringContaining(`/products/${first}`)]);
    expect(shown[0].find('[data-test="not-in-store"]').exists()).toBe(false);
    expect(shown[1].find('[data-test="not-in-store"]').text()).toBe("Not in your store");
  });

  it("mark nothing without a store", async () => {
    serve();
    const { wrapper } = await mountAt(SavingsPage, "/products/savings");
    expect(wrapper.findAll('[data-test="alternative"]').length).toBeGreaterThan(0);
    expect(wrapper.find('[data-test="not-in-store"]').exists()).toBe(false);
  });
});

describe("the product lists", () => {
  const titles = (w: VueWrapper) => w.findAll('[data-test="product-row"]').map((r) => r.find("[title]").text());

  it("can show only products in my store, for what was bought and all of AH", async () => {
    serve((db) => {
      chosen(db);
      const ids = [...db.products, ...(db.catalogueProducts ?? [])].map((p) => p.webshop_id);
      db.assortment = { [MARKTPLEIN]: Object.fromEntries(ids.map((id) => [id, id === BREAD])) };
    });
    const { wrapper, router } = await mountAt(ProductsPage, "/products");
    const everything = titles(wrapper);
    expect(everything.length).toBeGreaterThan(1);

    const toggle = wrapper.find('[data-test="in-my-store"]');
    expect(toggle.attributes("aria-pressed")).toBe("false");
    await toggle.trigger("click");
    await settled();
    expect(router.currentRoute.value.query.store).toBe("mine");
    expect(wrapper.find('[data-test="in-my-store"]').attributes("aria-pressed")).toBe("true");
    expect(titles(wrapper)).toEqual(["AH Volkoren brood"]);

    await wrapper.find('[data-test="source-all"]').trigger("click");
    await settled();
    expect(titles(wrapper)).toEqual(["AH Volkoren brood"]);
  });

  it("offers no store filter without a store", async () => {
    serve();
    const { wrapper } = await mountAt(ProductsPage, "/products?store=mine");
    expect(wrapper.find('[data-test="in-my-store"]').exists()).toBe(false);
    expect(titles(wrapper).length).toBeGreaterThan(1);
  });
});
