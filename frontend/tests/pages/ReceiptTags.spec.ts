import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import type { MockDb } from "../../src/mocks/db";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import OverviewPage from "../../src/pages/OverviewPage.vue";
import ReceiptPage from "../../src/pages/ReceiptPage.vue";
import ReceiptsPage from "../../src/pages/ReceiptsPage.vue";

type Page = typeof ReceiptsPage | typeof ReceiptPage | typeof OverviewPage;

/** Serve a database whose receipts carry some tags and exclusions, and return it. */
function serve(marks: Record<number, { tags?: string[]; excluded?: boolean }> = {}): MockDb {
  const db = makeDb(fixtures);
  for (const r of db.receipts) Object.assign(r, marks[r.id] ?? {});
  server.use(...handlers(db));
  return db;
}

async function mountAt(component: Page, path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(component, {
    global: { plugins: [router, i18n], stubs: { EChart: true } },
    attachTo: document.body,
  });
  await settled();
  return { wrapper, router };
}

const chips = (w: ReturnType<typeof mount>) => w.findAll('[data-test="tag-chip"]').map((c) => c.text().replace("×", "").trim());

describe("ReceiptPage tags and exclusion", () => {
  it("adds and removes tags on the viewer's own receipt", async () => {
    const db = serve({ 1: { tags: ["Party"] } });
    const { wrapper } = await mountAt(ReceiptPage, "/receipts/3?scope=me");
    expect(chips(wrapper)).toEqual([]);
    const options = wrapper.findAll("datalist option").map((o) => o.attributes("value"));
    expect(options).toEqual(["Party"]);

    await wrapper.find('[data-test="tag-input"]').setValue("  for   work ");
    await wrapper.find('[data-test="add-tag"]').trigger("submit");
    await settled();
    await wrapper.find('[data-test="tag-input"]').setValue("party");
    await wrapper.find('[data-test="add-tag"]').trigger("submit");
    await settled();

    expect(chips(wrapper)).toEqual(["for work", "Party"]);
    expect(db.receipts.find((r) => r.id === 3)!.tags).toEqual(["for work", "Party"]);
    expect((wrapper.find('[data-test="tag-input"]').element as HTMLInputElement).value).toBe("");

    await wrapper.findAll('[data-test="remove-tag"]')[0].trigger("click");
    await settled();
    expect(chips(wrapper)).toEqual(["Party"]);
    expect(db.receipts.find((r) => r.id === 3)!.tags).toEqual(["Party"]);
  });

  it("excludes the receipt from statistics and shows it", async () => {
    const db = serve();
    const { wrapper } = await mountAt(ReceiptPage, "/receipts/3?scope=me");
    expect(wrapper.find('[data-test="excluded-banner"]').exists()).toBe(false);

    await wrapper.find('[data-test="exclude-toggle"]').setValue(true);
    await settled();

    expect(db.receipts.find((r) => r.id === 3)!.excluded).toBe(true);
    expect(wrapper.find('[data-test="excluded-banner"]').text()).toContain("excluded from statistics");
    await wrapper.find('[data-test="exclude-toggle"]').setValue(false);
    await settled();
    expect(db.receipts.find((r) => r.id === 3)!.excluded).toBe(false);
    expect(wrapper.find('[data-test="excluded-banner"]').exists()).toBe(false);
  });

  it("shows a household member's tags without letting the viewer change them", async () => {
    serve({ 2: { tags: ["holiday"], excluded: true } });
    const { wrapper } = await mountAt(ReceiptPage, `/receipts/2?scope=household:${HOUSEHOLD_ID}`);

    expect(chips(wrapper)).toEqual(["holiday"]);
    expect(wrapper.find('[data-test="excluded-banner"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="tag-input"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="exclude-toggle"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="remove-tag"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="owner-only"]').exists()).toBe(true);
  });

  it("puts the exclude box back when saving fails", async () => {
    serve();
    server.use(http.patch("/api/receipts/3", () => HttpResponse.json({ detail: "no" }, { status: 500 })));
    const { wrapper } = await mountAt(ReceiptPage, "/receipts/3?scope=me");
    const box = wrapper.find('[data-test="exclude-toggle"]');

    await box.setValue(true);
    await settled();

    expect(wrapper.find('[data-test="save-error"]').exists()).toBe(true);
    expect((box.element as HTMLInputElement).checked).toBe(false);
  });

  it("says so when saving fails", async () => {
    serve();
    const { wrapper } = await mountAt(ReceiptPage, "/receipts/3?scope=me");
    await wrapper.find('[data-test="tag-input"]').setValue("x".repeat(40) + "y");
    await wrapper.find('[data-test="add-tag"]').trigger("submit");
    await settled();
    expect(wrapper.find('[data-test="save-error"]').exists()).toBe(true);
    expect(chips(wrapper)).toEqual([]);
  });
});

describe("ReceiptsPage tags and exclusion", () => {
  const LIST = "/receipts?scope=me&period=month&date=2026-11-15";
  const ids = (w: ReturnType<typeof mount>) =>
    w.findAll('[data-test="receipt"] a').map((a) => Number(a.attributes("href")!.split("?")[0].split("/").pop()));

  it("shows tag chips and marks excluded receipts", async () => {
    serve({ 3: { tags: ["party", "work"], excluded: true }, 5: { tags: ["work"] } });
    const { wrapper } = await mountAt(ReceiptsPage, LIST);

    const rows = wrapper.findAll('[data-test="receipt"]');
    expect(ids(wrapper)).toEqual([5, 3]);
    expect(rows[0].findAll('[data-test="tag-chip"]').map((c) => c.text())).toEqual(["work"]);
    expect(rows[0].find('[data-test="excluded-chip"]').exists()).toBe(false);
    expect(rows[1].findAll('[data-test="tag-chip"]').map((c) => c.text())).toEqual(["party", "work"]);
    expect(rows[1].find('[data-test="excluded-chip"]').text()).toBe("Excluded");
  });

  it("filters by one or more tags through the URL", async () => {
    serve({ 3: { tags: ["party"] }, 5: { tags: ["work"] }, 1: { tags: ["work"] } });
    const { wrapper, router } = await mountAt(ReceiptsPage, LIST);
    const options = () => wrapper.findAll('[data-test="tag-option"]');
    expect(options().map((o) => o.attributes("value"))).toEqual(["work", "party"]);

    await options()[1].setValue(true);
    await settled();
    expect(router.currentRoute.value.query.tag).toEqual(["party"]);
    expect(ids(wrapper)).toEqual([3]);

    await options()[0].setValue(true);
    await settled();
    expect(router.currentRoute.value.query.tag).toEqual(["party", "work"]);
    expect(ids(wrapper)).toEqual([5, 3]);
  });

  it("shows all, only counted or only excluded receipts", async () => {
    serve({ 3: { excluded: true } });
    const { wrapper, router } = await mountAt(ReceiptsPage, LIST);
    const select = wrapper.find('[data-test="receipt-show"]');
    expect(ids(wrapper)).toEqual([5, 3]);

    await select.setValue("counted");
    await settled();
    expect(router.currentRoute.value.query.excluded).toBe("counted");
    expect(ids(wrapper)).toEqual([5]);

    await select.setValue("only");
    await settled();
    expect(ids(wrapper)).toEqual([3]);

    await wrapper.find('[data-test="reset-filters"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query.excluded).toBeUndefined();
    expect(ids(wrapper)).toEqual([5, 3]);
  });
});

describe("OverviewPage excluded receipts", () => {
  const NOVEMBER = "/?scope=me&period=month&date=2026-11-15";

  it("leaves an excluded receipt out and links to it in a note", async () => {
    serve({ 3: { excluded: true } });
    const { wrapper } = await mountAt(OverviewPage, NOVEMBER);

    const note = wrapper.find('[data-test="excluded-note"]');
    expect(note.text()).toContain("1 receipt excluded (€ 15,39)");
    const link = note.find("a");
    expect(link.attributes("href")).toBe("/receipts?scope=me&period=month&date=2026-11-01&excluded=only");
    const spent = wrapper.findAll('[data-test="stat"]').find((s) => s.text().startsWith("Spent"))!;
    expect(spent.text()).toContain("€ 12,01");
  });

  it("shows no note without excluded receipts", async () => {
    serve();
    const { wrapper } = await mountAt(OverviewPage, NOVEMBER);
    expect(wrapper.find('[data-test="excluded-note"]').exists()).toBe(false);
    const spent = wrapper.findAll('[data-test="stat"]').find((s) => s.text().startsWith("Spent"))!;
    expect(spent.text()).toContain("€ 27,40");
  });
});
