import { afterEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { held, settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import CategoriesPage from "../../src/pages/CategoriesPage.vue";

let mounted: VueWrapper | null = null;

let currentRouter: ReturnType<typeof createRouter>;

async function mountPage(path = "/categories") {
  const router = createRouter({ history: createMemoryHistory(), routes });
  currentRouter = router;
  router.push(path);
  await router.isReady();
  mounted = mount(CategoriesPage, {
    attachTo: document.body,
    global: { plugins: [router, i18n] },
  });
  await settled();
  return mounted;
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

/** Wait for menus and dialogs, which render in a portal after a tick. */
const settle = async () => {
  await settled();
  await new Promise((r) => setTimeout(r, 0));
  await settled();
};

async function createGroupNamed(wrapper: VueWrapper, name: string) {
  await wrapper.find('input[name="group-name"]').setValue(name);
  await wrapper.find('[data-test="create-group"]').trigger("submit");
  await settled();
}

const node = (wrapper: VueWrapper, name: string) =>
  wrapper.findAll('[data-test="node"]').find((n) => n.find('[data-test="node-name"]').text() === name)!;

async function openMenu(wrapper: VueWrapper, name: string) {
  const trigger = node(wrapper, name).find('[data-test="node-menu"]');
  await trigger.trigger("keydown", { key: "Enter" });
  await settle();
}

function menuItem(text: string): HTMLElement {
  const items = [...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')];
  const item = items.find((i) => i.textContent?.trim() === text);
  if (!item) throw new Error(`no menu item "${text}" in ${items.map((i) => i.textContent)}`);
  return item;
}

async function pick(text: string) {
  menuItem(text).click();
  await settle();
}

describe("CategoriesPage groups", () => {
  it("lists the existing groups and a created group", async () => {
    const wrapper = await mountPage();
    expect(wrapper.findAll('[data-test="group"]').map((g) => g.text())).toEqual(
      expect.arrayContaining([expect.stringContaining("Zuivel")]),
    );
    await createGroupNamed(wrapper, "Snacks");
    expect(wrapper.findAll('[data-test="group"]').some((g) => g.text().includes("Snacks"))).toBe(true);
  });

  it("renames and recolors a group", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    const row = wrapper.findAll('[data-test="group"]').find((g) => g.text().includes("Snacks"))!;
    await row.find('[data-test="edit-group"]').trigger("click");
    await settle();
    const input = document.body.querySelector<HTMLInputElement>('input[name="edit-name"]')!;
    input.value = "Borrelhapjes";
    input.dispatchEvent(new Event("input"));
    // The fourth swatch is teal, slot 1 of the category palette.
    document.body.querySelectorAll<HTMLInputElement>('input[name="edit-color"]')[3].click();
    document.body.querySelector<HTMLElement>('[data-test="save-group"]')!.click();
    await settle();
    const renamed = wrapper.findAll('[data-test="group"]').find((g) => g.text().includes("Borrelhapjes"))!;
    expect(renamed.text()).not.toContain("Snacks");
    expect(renamed.find("span").attributes("style")).toContain("var(--color-cat-1)");
  });

  it("offers nine swatches and a custom colour", async () => {
    const wrapper = await mountPage();
    expect(wrapper.findAll('input[name="group-color"][type="radio"]')).toHaveLength(9);
    const custom = wrapper.find('input[name="group-color-custom"]');
    expect(custom.attributes("type")).toBe("color");
    expect(custom.attributes("aria-label")).toBe("Custom colour");
  });

  it("creates a group with a custom colour", async () => {
    const wrapper = await mountPage();
    await wrapper.find('input[name="group-color-custom"]').setValue("#123456");
    expect(wrapper.findAll<HTMLInputElement>('input[name="group-color"]').some((r) => r.element.checked)).toBe(false);
    await createGroupNamed(wrapper, "Snacks");
    const row = wrapper.findAll('[data-test="group"]').find((g) => g.text().includes("Snacks"))!;
    expect(row.find("span").attributes("style")).toContain("rgb(18, 52, 86)");
  });

  it("shows a colour outside the swatches as the custom colour when editing", async () => {
    const wrapper = await mountPage();
    await wrapper.find('input[name="group-color-custom"]').setValue("#ea580c");
    await createGroupNamed(wrapper, "Snacks");
    const row = wrapper.findAll('[data-test="group"]').find((g) => g.text().includes("Snacks"))!;
    await row.find('[data-test="edit-group"]').trigger("click");
    await settle();
    const custom = document.body.querySelector<HTMLInputElement>('input[name="edit-color-custom"]')!;
    expect(custom.value).toBe("#ea580c");
    expect(custom.dataset.selected).toBe("true");
    expect(custom.getAttribute("aria-label")).toBe("Custom colour (chosen)");
    expect([...document.body.querySelectorAll<HTMLInputElement>('input[name="edit-color"]')].some((r) => r.checked)).toBe(false);
  });

  it("deletes a group", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    const row = wrapper.findAll('[data-test="group"]').find((g) => g.text().includes("Snacks"))!;
    await row.find('[data-test="delete-group"]').trigger("click");
    await settle();
    document.body.querySelector<HTMLElement>('[data-test="confirm-delete"]')!.click();
    await settle();
    expect(wrapper.text()).not.toContain("Snacks");
  });
});

describe("CategoriesPage tree", () => {
  it("shows the badge of a node and moves it to another group", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    const chips = "Chips, noten, snoep";
    expect(node(wrapper, chips).find('[data-test="node-badge"]').exists()).toBe(false);

    await openMenu(wrapper, chips);
    await pick("Snacks");
    expect(node(wrapper, chips).find('[data-test="node-badge"]').text()).toBe("Snacks");

    await openMenu(wrapper, chips);
    await pick("Zuivel");
    expect(node(wrapper, chips).find('[data-test="node-badge"]').text()).toBe("Zuivel");
  });

  it("removes a node from its group", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    await openMenu(wrapper, "Chips, noten, snoep");
    await pick("Snacks");
    await openMenu(wrapper, "Chips, noten, snoep");
    await pick("Remove from group");
    expect(node(wrapper, "Chips, noten, snoep").find('[data-test="node-badge"]').exists()).toBe(false);
  });

  it("keeps levels below the top collapsed until expanded", async () => {
    const wrapper = await mountPage();
    const names = () => wrapper.findAll('[data-test="node-name"]').map((n) => n.text());
    expect(names()).toContain("Zuivel, eieren");
    expect(names()).not.toContain("Melk");
    await node(wrapper, "Zuivel, eieren").find('[data-test="node-toggle"]').trigger("click");
    expect(names()).toContain("Melk");
    expect(names()).not.toContain("Halfvolle melk");
  });
});

describe("CategoriesPage details", () => {
  it("does not refetch lines when a node is added to a group", async () => {
    let lineRequests = 0;
    server.use(
      http.get("/api/lines", () => {
        lineRequests++;
        return HttpResponse.json([]);
      }),
    );
    const wrapper = await mountPage();
    const before = lineRequests;
    expect(before).toBeGreaterThan(0);
    await createGroupNamed(wrapper, "Snacks");
    await openMenu(wrapper, "Chips, noten, snoep");
    await pick("Snacks");
    expect(node(wrapper, "Chips, noten, snoep").find('[data-test="node-badge"]').exists()).toBe(true);
    expect(lineRequests).toBe(before);
  });

  it("keeps groups and tree when lines fail to load", async () => {
    server.use(http.get("/api/lines", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountPage();
    expect(wrapper.findAll('[data-test="group"]').length).toBeGreaterThan(0);
    expect(wrapper.findAll('[data-test="node"]').length).toBeGreaterThan(0);
    expect(wrapper.find('[data-test="fix-error"]').exists()).toBe(true);
  });

  it("shows an inherited group as a muted label and a direct group as a badge", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Bakker");
    // In the fixtures "Brood, gebak" and its child "Brood" are in no group.
    await openMenu(wrapper, "Brood, gebak");
    await pick("Bakker");
    await node(wrapper, "Brood, gebak").find('[data-test="node-toggle"]').trigger("click");

    expect(node(wrapper, "Brood, gebak").find('[data-test="node-badge"]').text()).toBe("Bakker");
    expect(node(wrapper, "Brood, gebak").find('[data-test="node-inherited"]').exists()).toBe(false);
    const child = node(wrapper, "Brood");
    expect(child.find('[data-test="node-badge"]').exists()).toBe(false);
    expect(child.find('[data-test="node-inherited"]').text()).toBe("via Bakker");
  });

  it("shows a loading state for the products to fix until lines arrive", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    server.use(
      http.get("/api/lines", async () => {
        await held(gate);
        return HttpResponse.json([]);
      }),
    );
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push("/categories");
    await router.isReady();
    mounted = mount(CategoriesPage, { attachTo: document.body, global: { plugins: [router, i18n] } });
    await settled();
    expect(mounted.find('[data-test="fix-loading"]').text()).toBe("Loading products…");
    release();
    await settled();
    expect(mounted.find('[data-test="fix-loading"]').exists()).toBe(false);
  });

  it("shows no empty message for products to fix when the taxonomy fails", async () => {
    server.use(http.get("/api/taxonomy", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="fix-error"]').exists()).toBe(true);
    expect(wrapper.text()).not.toContain("Nothing to fix");
  });

  it("keeps the typed name when creating a group fails", async () => {
    server.use(http.post("/api/groups", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    expect((wrapper.find('input[name="group-name"]').element as HTMLInputElement).value).toBe("Snacks");
  });
});

describe("CategoriesPage products to fix", () => {
  it("links a category and a group to their products", async () => {
    const wrapper = await mountPage();
    const dairy = wrapper.findAll('[data-test="node-name"]').find((n) => n.text() === "Zuivel, eieren")!;
    expect(dairy.attributes("href")).toBe("/products?taxonomy=1101");
    const group = wrapper.findAll('[data-test="group-products"]').find((g) => g.text() === "Zuivel")!;
    expect(group.attributes("href")).toBe("/products?group=group:dairy");
  });

  it("opens the fix of the product named in the URL and then drops it from the URL", async () => {
    await mountPage("/categories?fix=900000");
    await settle();
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Fix DIV ARTIKEL");
    expect(currentRouter.currentRoute.value.query.fix).toBeUndefined();
  });

  it("lists an unknown product with its total spent", async () => {
    const wrapper = await mountPage();
    const rows = wrapper.findAll('[data-test="fix-row"]');
    expect(rows).toHaveLength(1);
    expect(rows[0].text()).toContain("DIV ARTIKEL");
    expect(rows[0].text()).toContain("€ 7,00");
  });

  it("moves a product fixed to a group into the overrides", async () => {
    const wrapper = await mountPage();
    await createGroupNamed(wrapper, "Snacks");
    await wrapper.find('[data-test="fix-row"] button').trigger("click");
    await settle();
    const choice = [...document.body.querySelectorAll<HTMLElement>('[data-test="fix-group"]')].find((b) =>
      b.textContent?.includes("Snacks"),
    )!;
    choice.click();
    await settle();

    expect(wrapper.findAll('[data-test="fix-row"]')).toHaveLength(0);
    const overrides = wrapper.findAll('[data-test="override"]');
    expect(overrides).toHaveLength(1);
    expect(overrides[0].text()).toContain("Snacks");
  });

  it("fixes a product to an AH category found by search and removes the override", async () => {
    const wrapper = await mountPage();
    await wrapper.find('[data-test="fix-row"] button').trigger("click");
    await settle();
    const search = document.body.querySelector<HTMLInputElement>('input[name="category-search"]')!;
    search.value = "jonge";
    search.dispatchEvent(new Event("input"));
    await settle();
    const options = [...document.body.querySelectorAll<HTMLElement>('[data-test="fix-category"]')];
    expect(options).toHaveLength(1);
    expect(options[0].textContent).toContain("Zuivel, eieren › Kaas › Jonge kaas");
    options[0].click();
    await settle();

    const override = wrapper.find('[data-test="override"]');
    expect(override.text()).toContain("Jonge kaas");
    await override.find("button").trigger("click");
    await settle();
    expect(wrapper.findAll('[data-test="override"]')).toHaveLength(0);
    expect(wrapper.findAll('[data-test="fix-row"]')).toHaveLength(1);
  });
});

/** The fixtures with the bread's category estimated from a similar product. */
function serveEstimatedBread() {
  const db = makeDb(fixtures);
  db.lines = db.lines.map((l) => (l.webshop_id === 3001 ? { ...l, category_estimated: true } : l));
  server.use(...handlers(db));
}

describe("CategoriesPage estimates and suggestions", () => {
  it("offers the suggested category as a one-click fix", async () => {
    const wrapper = await mountPage();
    await wrapper.find('[data-test="fix-row"] button').trigger("click");
    await settle();
    const suggestion = document.body.querySelector<HTMLElement>('[data-test="fix-suggestion"]')!;
    expect(suggestion.textContent).toContain("Chips, noten, snoep › Snacks");
    expect(suggestion.textContent).toContain("Category of the AH product AH Borrelnootjes");
    suggestion.click();
    await settle();

    expect(wrapper.findAll('[data-test="fix-row"]')).toHaveLength(0);
    expect(wrapper.find('[data-test="override"]').text()).toContain("Chips, noten, snoep › Snacks");
  });

  it("shows no suggestion for a product without one, or when suggestions fail", async () => {
    server.use(http.get("/api/category-suggestions", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const wrapper = await mountPage();
    await wrapper.find('[data-test="fix-row"] button').trigger("click");
    await settle();
    expect(document.body.querySelector('[data-test="fix-suggestion"]')).toBeNull();
    expect(document.body.querySelectorAll('[data-test="fix-group"]').length).toBeGreaterThan(0);
  });

  it("lists products with an estimated category and fixes one", async () => {
    serveEstimatedBread();
    const wrapper = await mountPage();
    const rows = wrapper.findAll('[data-test="estimated-row"]');
    expect(rows).toHaveLength(1);
    expect(rows[0].text()).toContain("AH Volkoren brood");
    expect(rows[0].text()).toContain("Brood, gebak › Brood");
    expect(rows[0].find('[data-test="estimated-badge"]').text()).toBe("estimated");
    expect(wrapper.findAll('[data-test="fix-row"]').map((r) => r.text())).not.toContain("AH Volkoren brood");

    await rows[0].find("button").trigger("click");
    await settle();
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Fix AH Volkoren brood");
    const choice = [...document.body.querySelectorAll<HTMLElement>('[data-test="fix-group"]')].find((b) =>
      b.textContent?.includes("Zuivel"),
    )!;
    choice.click();
    await settle();
    expect(wrapper.find('[data-test="estimated-panel"]').exists()).toBe(false);
  });

  it("offers a suggestion for a known product that AH gives no category", async () => {
    const db = makeDb(fixtures);
    const bread = db.lines.find((l) => l.webshop_id === 3001)!;
    db.lines = db.lines.map((l) => (l.webshop_id === 3001 ? { ...l, category_path: [], drill_path: [] } : l));
    db.suggestions = [
      { hq_id: bread.hq_id, path: [{ id: 1301, name: "Brood, gebak" }, { id: 13, name: "Brood" }], title: "AH Tijgerbrood", score: 0.7 },
    ];
    server.use(...handlers(db));
    const wrapper = await mountPage();
    const row = wrapper.findAll('[data-test="fix-row"]').find((r) => r.text().includes("AH Volkoren brood"))!;
    await row.find("button").trigger("click");
    await settle();
    const suggestion = document.body.querySelector<HTMLElement>('[data-test="fix-suggestion"]')!;
    expect(suggestion.textContent).toContain("Brood, gebak › Brood");
    expect(suggestion.textContent).toContain("Category of the AH product AH Tijgerbrood");
    suggestion.click();
    await settle();
    expect(wrapper.findAll('[data-test="fix-row"]').some((r) => r.text().includes("AH Volkoren brood"))).toBe(false);
  });

  it("has no estimated panel without estimates", async () => {
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="estimated-panel"]').exists()).toBe(false);
  });
});
