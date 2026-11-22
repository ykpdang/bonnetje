import { afterEach, describe, expect, it } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import AppShell from "../../src/components/AppShell.vue";
import { DEBOUNCE_MS } from "../../src/lib/search";

const mounted: VueWrapper[] = [];

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
});

async function mountAt(path: string, isAdmin = false) {
  server.use(
    http.get("/api/me", () =>
      HttpResponse.json({ id: "u", email: null, display_name: "Dana", is_admin: isAdmin, households: [] }),
    ),
  );
  const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
  router.push(path);
  await router.isReady();
  const wrapper = mount(AppShell, { global: { plugins: [router, i18n] }, attachTo: document.body });
  mounted.push(wrapper);
  await settled();
  return { wrapper, router };
}

const press = (key: string, init: KeyboardEventInit = {}, target: EventTarget = document.body) =>
  target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init }));

const input = () => document.querySelector<HTMLInputElement>('[data-test="search-input"]');
const dialog = () => document.querySelector('[data-test="search-dialog"]');

async function openSearch() {
  press("k", { ctrlKey: true });
  await settled();
  expect(dialog()).not.toBeNull();
}

async function type(text: string) {
  const el = input()!;
  el.value = text;
  el.dispatchEvent(new Event("input", { bubbles: true }));
  await new Promise((resolve) => setTimeout(resolve, DEBOUNCE_MS + 60));
  await settled();
}

const options = () => [...document.querySelectorAll<HTMLElement>('[data-test="search-option"]')];
const labels = () => options().map((o) => o.querySelector("span")!.textContent!.trim());
const groupLabels = () =>
  [...document.querySelectorAll('[role="group"]')].map((g) =>
    document.getElementById(g.getAttribute("aria-labelledby")!)!.textContent!.trim(),
  );
const groupOptions = (key: string) =>
  [...document.querySelectorAll<HTMLElement>(`[data-test="search-group-${key}"] [role="option"]`)].map((o) =>
    o.querySelector("span")!.textContent!.trim(),
  );
const selected = () => options().filter((o) => o.getAttribute("aria-selected") === "true");

describe("search palette: opening", () => {
  it("opens with Ctrl+K and Cmd+K, and closes again with the same keys", async () => {
    await mountAt("/");
    await openSearch();
    press("k", { ctrlKey: true });
    await flushPromises();
    expect(dialog()).toBeNull();
    press("k", { metaKey: true });
    await flushPromises();
    expect(dialog()).not.toBeNull();
  });

  it("opens with a slash", async () => {
    await mountAt("/");
    press("/");
    await settled();
    expect(dialog()).not.toBeNull();
  });

  it("opens from the search button, which has a name for screen readers", async () => {
    const { wrapper } = await mountAt("/");
    const button = wrapper.find('[data-test="search-button"]');
    expect(button.attributes("aria-label")).toBe("Search");
    await button.trigger("click");
    await settled();
    expect(dialog()).not.toBeNull();
  });

  it("does not open on a slash while typing in a field", async () => {
    await mountAt("/");
    const field = document.createElement("input");
    document.body.append(field);
    field.focus();
    press("/", {}, field);
    await flushPromises();
    expect(dialog()).toBeNull();
    field.remove();
  });

  it("opens with Ctrl+K even while typing in a field", async () => {
    await mountAt("/");
    const field = document.createElement("input");
    document.body.append(field);
    field.focus();
    press("k", { ctrlKey: true }, field);
    await settled();
    expect(dialog()).not.toBeNull();
    field.remove();
  });

  it("has dialog semantics and a combobox over a listbox", async () => {
    await mountAt("/");
    await openSearch();
    expect(dialog()!.getAttribute("role")).toBe("dialog");
    expect(dialog()!.getAttribute("aria-labelledby")).toBeTruthy();
    expect(input()!.getAttribute("role")).toBe("combobox");
    const list = document.getElementById(input()!.getAttribute("aria-controls")!)!;
    expect(list.getAttribute("role")).toBe("listbox");
    expect(input()!.getAttribute("aria-activedescendant")).toBe(selected()[0].id);
  });

  it("puts focus in the box, and back on the search button when it closes", async () => {
    const { wrapper } = await mountAt("/");
    const button = wrapper.get<HTMLButtonElement>('[data-test="search-button"]');
    button.element.focus();
    await button.trigger("click");
    await settled();
    expect(document.activeElement).toBe(input());
    press("Escape", {}, input()!);
    await settled();
    expect(dialog()).toBeNull();
    expect(document.activeElement).toBe(button.element);
  });
});

describe("search palette: pages and actions", () => {
  it("lists the pages first, with Admin only for admins", async () => {
    await mountAt("/");
    await openSearch();
    expect(groupLabels()).toEqual(["Pages and actions"]);
    const names = labels();
    expect(names).toEqual([
      "Overview",
      "Insights",
      "Receipts",
      "Products",
      "Save money",
      "Bonus",
      "Data quality",
      "Categories",
      "Households",
      "Settings",
      "Sync now",
    ]);
    expect(names).not.toContain("Admin");
  });

  it("offers Admin to admins", async () => {
    await mountAt("/", true);
    await openSearch();
    expect(labels()).toContain("Admin");
  });

  it("filters pages and actions as you type", async () => {
    await mountAt("/");
    await openSearch();
    await type("sync");
    expect(groupOptions("pages")).toEqual(["Sync now"]);
  });

  it("opens a page with Enter, keeping the household and period of Overview and Receipts", async () => {
    const { router } = await mountAt("/?scope=household:h1&period=week&date=2026-11-02");
    await openSearch();
    await type("receipts");
    press("Enter", {}, input()!);
    await settled();
    expect(router.currentRoute.value.path).toBe("/receipts");
    expect(router.currentRoute.value.query).toMatchObject({ scope: "household:h1", period: "week", date: "2026-11-02" });
    expect(dialog()).toBeNull();
  });

  it("starts a sync with the Sync now action", async () => {
    await mountAt("/");
    let started = 0;
    server.use(
      http.post("/api/sync", () => {
        started += 1;
        return HttpResponse.json({
          status: "ok",
          platform: "ios",
          last_sync_at: null,
          last_sync_error: null,
          last_sync_warning: null,
          sync: { state: "queued", done: 0, total: null },
          login_urls: { ios: "", android: "" },
        });
      }),
    );
    await openSearch();
    await type("sync now");
    press("Enter", {}, input()!);
    await settled();
    expect(started).toBe(1);
    expect(dialog()).toBeNull();
  });
});

describe("search palette: grouped results", () => {
  it("groups products, receipts and categories under a typed word", async () => {
    await mountAt("/");
    await openSearch();
    await type("melk");
    expect(groupLabels()).toEqual(["Products", "Categories"]);
    expect(groupOptions("products").length).toBeGreaterThan(0);
    expect(groupOptions("products").every((n) => /melk/i.test(n))).toBe(true);
    expect(groupOptions("categories")).toEqual(expect.arrayContaining(["Melk", "Halfvolle melk"]));
  });

  describe("all of AH", () => {
    const range = (webshop_id: number, title: string, times_bought = 0) => ({
      webshop_id,
      title,
      brand: "Merk",
      sales_unit_size: "1 l",
      image_url: null,
      shelf_cents: 199,
      unit_price_cents: 199,
      unit_price_unit: "l" as const,
      times_bought,
      taxonomy_id: null,
    });

    it("adds a group of products from the whole range that are not already listed", async () => {
      const db = makeDb(fixtures);
      db.catalogueProducts = [range(99001, "Havermelk"), range(99002, "Sojamelk", 2)];
      server.use(...handlers(db));
      const { router } = await mountAt("/");
      await openSearch();
      await type("melk");
      expect(groupLabels()).toEqual(["Products", "All of AH", "Categories"]);
      expect(groupOptions("catalogue")).toEqual(["Havermelk", "Sojamelk", "Search all of AH for “melk”"]);
      const hints = [...document.querySelectorAll('[data-test="search-group-catalogue"] [role="option"]')].map(
        (o) => o.textContent,
      );
      expect(hints[0]).toContain("€ 1,99");
      expect(hints[1]).toContain("bought 2 times");
      expect(groupOptions("products")).not.toContain("Havermelk");
      options().find((o) => o.textContent!.includes("Havermelk"))!.click();
      await settled();
      expect(router.currentRoute.value.fullPath).toBe("/products/99001?scope=me");
    });

    it("opens the Products page on all of AH with the search", async () => {
      const db = makeDb(fixtures);
      db.catalogueProducts = [range(99001, "Havermelk")];
      server.use(...handlers(db));
      const { router } = await mountAt("/");
      await openSearch();
      await type("melk");
      options().find((o) => o.textContent!.includes("Search all of AH"))!.click();
      await settled();
      expect(router.currentRoute.value.path).toBe("/products");
      expect(router.currentRoute.value.query).toEqual({ scope: "me", source: "all", q: "melk" });
    });

    it("shows no group when AH's range has nothing more", async () => {
      server.use(
        http.get("/api/catalogue/products", () => HttpResponse.json({ items: [], total: 0 })),
      );
      await mountAt("/");
      await openSearch();
      await type("melk");
      expect(groupLabels()).not.toContain("All of AH");
    });

    it("still shows the other results when AH's range cannot be loaded", async () => {
      server.use(http.get("/api/catalogue/products", () => HttpResponse.json({}, { status: 500 })));
      await mountAt("/");
      await openSearch();
      await type("melk");
      expect(groupOptions("products").length).toBeGreaterThan(0);
      expect(groupLabels()).not.toContain("All of AH");
    });
  });

  it("finds an excluded receipt and marks it", async () => {
    const db = makeDb(fixtures);
    db.receipts.find((r) => r.id === 5)!.excluded = true;
    server.use(...handlers(db));
    await mountAt("/");
    await openSearch();
    await type("17 nov");
    expect(groupOptions("receipts")).toEqual(["17 Nov 2026 · AH Centrum, Amsterdam"]);
    expect(document.querySelector('[data-test="search-group-receipts"]')!.textContent).toContain("Excluded");
  });

  it("says how many excluded purchases a product has", async () => {
    server.use(
      http.get("/api/products", () =>
        HttpResponse.json({
          items: [
            {
              webshop_id: 1,
              hq_id: 1,
              title: "Party cola",
              name: "Party cola",
              brand: null,
              sales_unit_size: null,
              image_url: null,
              spent_cents: 0,
              times_bought: 0,
              excluded_times: 2,
              last_bought_at: "2026-11-01T00:00:00Z",
              shelf_price_cents: null,
              weighed: false,
              category_estimated: false,
            },
          ],
          total: 1,
        }),
      ),
    );
    await mountAt("/");
    await openSearch();
    await type("cola");
    expect(document.querySelector('[data-test="search-group-products"]')!.textContent).toContain("2 excluded purchases");
  });

  it("finds products and receipts by what you type, and opens the receipt picked", async () => {
    const { router } = await mountAt("/");
    await openSearch();
    await type("MÉLK");
    expect(groupOptions("products").length).toBeGreaterThan(0);
    await type("17 nov");
    expect(groupLabels()).toEqual(["Receipts"]);
    expect(groupOptions("receipts")).toEqual(["17 Nov 2026 · AH Centrum, Amsterdam"]);
    await type("15,39");
    expect(groupOptions("receipts")).toEqual(["3 Nov 2026 · AH Centrum, Amsterdam"]);
    await type("centrum");
    expect(groupOptions("receipts")).toEqual(["17 Nov 2026 · AH Centrum, Amsterdam", "3 Nov 2026 · AH Centrum, Amsterdam", "5 Oct 2026 · AH Centrum, Amsterdam", "12 Nov 2025 · AH Centrum, Amsterdam"]);
    await type("17 nov");
    press("Enter", {}, input()!);
    await settled();
    expect(router.currentRoute.value.path).toBe("/receipts/5");
  });

  it("finds an own group and opens the products of it", async () => {
    const { router } = await mountAt("/");
    await openSearch();
    await type("borrel");
    expect(groupOptions("categories")[0]).toBe("Borrel");
    press("Enter", {}, input()!);
    await settled();
    expect(router.currentRoute.value.path).toBe("/products");
    expect(router.currentRoute.value.query.group).toBe("group:drinks");
  });

  it("opens the products of an AH category", async () => {
    const { router } = await mountAt("/");
    await openSearch();
    await type("halfvolle");
    const category = options().find((o) => o.textContent!.includes("Halfvolle melk") && o.id.includes("taxonomy"))!;
    category.click();
    await settled();
    expect(router.currentRoute.value.path).toBe("/products");
    expect(router.currentRoute.value.query.taxonomy).toBe("111");
  });

  it("opens a product page", async () => {
    const { router } = await mountAt("/");
    await openSearch();
    await type("melk");
    options().find((o) => o.id.startsWith("search-option-product:"))!.click();
    await settled();
    expect(router.currentRoute.value.path).toMatch(/^\/products\/\d+$/);
  });

  it("says when nothing was found", async () => {
    await mountAt("/");
    await openSearch();
    await type("zzzzqqq");
    expect(options()).toHaveLength(0);
    expect(document.querySelector('[role="status"]')!.textContent).toContain("zzzzqqq");
  });

  it("searches the household that is shown", async () => {
    const seen: string[] = [];
    server.use(
      http.get("/api/products", ({ request }) => {
        seen.push(new URL(request.url).searchParams.get("scope")!);
        return HttpResponse.json({ items: [], total: 0 });
      }),
    );
    await mountAt("/?scope=household:h1");
    await openSearch();
    await type("melk");
    expect(seen).toEqual(["household:h1"]);
  });

  it("ignores an older answer that arrives late", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get("/api/products", async ({ request }) => {
        const q = new URL(request.url).searchParams.get("q");
        if (q === "slow") await gate;
        const row = (name: string) => ({
          webshop_id: 1,
          hq_id: 1,
          title: name,
          name,
          brand: null,
          sales_unit_size: null,
          image_url: null,
          spent_cents: 100,
          times_bought: 1,
          excluded_times: 0,
          last_bought_at: "2026-11-01T00:00:00Z",
          shelf_price_cents: null,
          weighed: false,
          category_estimated: false,
        });
        return HttpResponse.json({ items: [row(q === "slow" ? "Old result" : "New result")], total: 1 });
      }),
    );
    await mountAt("/");
    await openSearch();
    const el = input()!;
    el.value = "slow";
    el.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, DEBOUNCE_MS + 60));
    el.value = "fast";
    el.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, DEBOUNCE_MS + 60));
    await flushPromises();
    release();
    await new Promise((resolve) => setTimeout(resolve, 50));
    await flushPromises();
    expect(groupOptions("products")).toEqual(["New result"]);
  });
});

describe("search palette: keyboard", () => {
  it("moves the selection with the arrow keys and wraps around", async () => {
    await mountAt("/");
    await openSearch();
    const first = options()[0];
    expect(selected()).toEqual([first]);
    press("ArrowDown", {}, input()!);
    await flushPromises();
    expect(selected()).toEqual([options()[1]]);
    expect(input()!.getAttribute("aria-activedescendant")).toBe(options()[1].id);
    press("ArrowUp", {}, input()!);
    press("ArrowUp", {}, input()!);
    await flushPromises();
    expect(selected()).toEqual([options().at(-1)]);
    press("ArrowDown", {}, input()!);
    await flushPromises();
    expect(selected()).toEqual([first]);
  });

  it("starts at the first result again after typing", async () => {
    await mountAt("/");
    await openSearch();
    press("ArrowDown", {}, input()!);
    await type("o");
    expect(selected()).toEqual([options()[0]]);
  });

  it("opens the selected result with Enter", async () => {
    const { router } = await mountAt("/");
    await openSearch();
    press("ArrowDown", {}, input()!);
    press("Enter", {}, input()!);
    await settled();
    expect(router.currentRoute.value.path).toBe("/insights");
  });

  it("closes with Escape", async () => {
    await mountAt("/");
    await openSearch();
    press("Escape", {}, input()!);
    await settled();
    expect(dialog()).toBeNull();
  });

  it("closes from the close button", async () => {
    await mountAt("/");
    await openSearch();
    document.querySelector<HTMLElement>('[data-test="search-close"]')!.click();
    await settled();
    expect(dialog()).toBeNull();
  });
});

describe("search palette: recent searches", () => {
  const stored = () => JSON.parse(localStorage.getItem("bonnetje:recent-searches") ?? "[]") as string[];

  it("remembers a search once a result is opened, newest first", async () => {
    await mountAt("/");
    await openSearch();
    await type("17 nov");
    press("Enter", {}, input()!);
    await settled();
    await openSearch();
    await type("receipts");
    press("Enter", {}, input()!);
    await settled();
    expect(stored()).toEqual(["receipts", "17 nov"]);
  });

  it("does not remember a search that opened nothing", async () => {
    await mountAt("/");
    await openSearch();
    await type("melk");
    press("Escape", {}, input()!);
    await settled();
    expect(stored()).toEqual([]);
  });

  it("shows them when the box is empty and searches again when one is chosen", async () => {
    localStorage.setItem("bonnetje:recent-searches", JSON.stringify(["17 nov", "centrum"]));
    await mountAt("/");
    await openSearch();
    expect(groupLabels()).toEqual(["Recent searches", "Pages and actions"]);
    expect(groupOptions("recent")).toEqual(["17 nov", "centrum"]);
    options()[1].click();
    await new Promise((resolve) => setTimeout(resolve, DEBOUNCE_MS + 60));
    await settled();
    expect(input()!.value).toBe("centrum");
    expect(groupOptions("receipts")).toEqual(["17 Nov 2026 · AH Centrum, Amsterdam", "3 Nov 2026 · AH Centrum, Amsterdam", "5 Oct 2026 · AH Centrum, Amsterdam", "12 Nov 2025 · AH Centrum, Amsterdam"]);
    expect(dialog()).not.toBeNull();
  });

  it("clears them", async () => {
    localStorage.setItem("bonnetje:recent-searches", JSON.stringify(["17 nov"]));
    await mountAt("/");
    await openSearch();
    document.querySelector<HTMLElement>('[data-test="search-clear-recent"]')!.click();
    await flushPromises();
    expect(groupOptions("recent")).toEqual([]);
    expect(stored()).toEqual([]);
  });

  it("works when storage is broken", async () => {
    localStorage.setItem("bonnetje:recent-searches", "{not json");
    await mountAt("/");
    await openSearch();
    expect(groupLabels()).toEqual(["Pages and actions"]);
    const setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = () => {
      throw new Error("denied");
    };
    try {
      await type("receipts");
      press("Enter", {}, input()!);
      await settled();
      expect(dialog()).toBeNull();
    } finally {
      Storage.prototype.setItem = setItem;
    }
  });
});
