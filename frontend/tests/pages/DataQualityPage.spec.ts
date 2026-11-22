import { afterEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import DataQualityPage from "../../src/pages/DataQualityPage.vue";
import type { DataQuality, EstimatedProduct } from "../../src/api/types";

const VEGA: EstimatedProduct = {
  hq_id: 501,
  webshop_id: 9501,
  name: "VEGA BURGER",
  title: "Vega burger",
  path: [
    { id: 70, name: "Vlees, vis, vega" },
    { id: 71, name: "Vegaburgers" },
  ],
  source_title: "Garden Gourmet burger",
  score: 0.95,
  spent_cents: 300,
  last_bought_at: "2026-11-10T12:00:00Z",
};

const QUALITY: DataQuality = {
  unparsed: [
    {
      id: 1,
      kind: "receipt",
      ah_id: "r-1",
      purchased_at: "2026-11-09T17:45:00Z",
      format: "receipt.gql.2",
      field: "posReceiptDetails.total",
      error: "total missing",
      found_at: "2026-11-21T08:00:00Z",
    },
    {
      id: 2,
      kind: "product",
      ah_id: "593687",
      purchased_at: null,
      format: "product.gql.2",
      field: null,
      error: "title missing",
      found_at: "2026-11-21T08:00:00Z",
    },
  ],
  uncategorized: [
    {
      hq_id: 900000,
      webshop_id: null,
      name: "DIV ARTIKEL",
      title: null,
      reason: "unresolved",
      spent_cents: 250,
      last_bought_at: "2026-11-10T12:00:00Z",
      suggestion: { path: [{ id: 22, name: "Snacks" }, { id: 2201, name: "Chips" }], title: "AH Borrelnootjes" },
    },
    {
      hq_id: 900001,
      webshop_id: 9001,
      name: "VALESS",
      title: "Valess Crispy sticks",
      reason: "no_category",
      spent_cents: 400,
      last_bought_at: "2026-11-10T12:00:00Z",
      suggestion: null,
    },
  ],
  estimated: [VEGA],
  unreconciled: [],
  sync_warnings: ["receipt.gql.2: address missing on 2 receipts"],
  last_sync_at: "2026-11-21T08:00:00Z",
};

/** Serve the given answers in order from GET /api/data-quality, repeating the last. */
function serveQuality(...answers: DataQuality[]) {
  const calls = { n: 0 };
  server.use(
    http.get("/api/data-quality", () => {
      const answer = answers[Math.min(calls.n, answers.length - 1)];
      calls.n += 1;
      return HttpResponse.json(answer);
    }),
  );
  return calls;
}

let mounted: VueWrapper | null = null;

async function mountPage() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/data");
  await router.isReady();
  mounted = mount(DataQualityPage, { global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

const find = (w: VueWrapper, test: string) => w.find(`[data-test="${test}"]`);

describe("DataQualityPage", () => {
  it("counts each kind of problem at the top", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    const value = (key: string) => find(wrapper, `count-${key}`).text();
    expect(value("unparsed")).toContain("Not readable");
    expect(value("unparsed")).toContain("2");
    expect(value("uncategorized")).toContain("2");
    expect(value("estimated")).toContain("1");
    expect(value("unreconciled")).toContain("0");
    expect(value("warnings")).toContain("1");
  });

  it("opens the sections that have something and shows the empty text in the others", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    const unparsed = find(wrapper, "section-unparsed");
    expect(unparsed.attributes("open")).toBeDefined();
    expect(unparsed.find('[data-test="section-count"]').text()).toBe("2");
    const unreconciled = find(wrapper, "section-unreconciled");
    expect(unreconciled.attributes("open")).toBeUndefined();
    expect(unreconciled.find('[data-test="section-empty"]').text()).toContain("adds up");
  });

  it("lists the receipts that could not be read, and says they are kept", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    const section = find(wrapper, "section-unparsed");
    expect(section.text()).toContain("They are kept, and read again automatically after an update.");
    const rows = section.findAll('[data-test="unparsed-row"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain("Receipt of 9 Nov 2026");
    expect(rows[0].text()).toContain("receipt.gql.2");
    expect(rows[0].text()).toContain("posReceiptDetails.total");
    expect(rows[0].text()).toContain("total missing");
    expect(rows[1].text()).toContain("Product 593687");
  });

  it("lists products without a category, with a suggestion and a link to the fix", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    const rows = find(wrapper, "section-uncategorized").findAll('[data-test="uncategorized-row"]');
    expect(rows[0].text()).toContain("DIV ARTIKEL");
    expect(rows[0].text()).toContain("Suggested: Snacks › Chips");
    expect(rows[0].find('[data-test="fix"]').attributes("href")).toBe("/categories?fix=900000");
    expect(rows[1].text()).toContain("Valess Crispy sticks");
    expect(rows[1].text()).toContain("AH gives this product no category");
  });

  it("accepts an estimated category as the user's own fix", async () => {
    const calls = serveQuality(QUALITY, { ...QUALITY, estimated: [] });
    let put: { hqId: string; body: unknown } | null = null;
    server.use(
      http.put("/api/overrides/:hqId", async ({ params, request }) => {
        put = { hqId: params.hqId as string, body: await request.json() };
        return HttpResponse.json({ hq_id: 501, group_id: null, taxonomy_id: 71 });
      }),
    );
    const wrapper = await mountPage();
    const row = find(wrapper, "section-estimated").find('[data-test="estimated-row"]');
    expect(row.text()).toContain("Vlees, vis, vega › Vegaburgers");
    expect(row.text()).toContain("From Garden Gourmet burger");
    expect(row.find('[data-test="change"]').attributes("href")).toBe("/categories?fix=501");

    await row.find('[data-test="accept"]').trigger("click");
    await settled();

    expect(put).toEqual({ hqId: "501", body: { taxonomy_id: 71 } });
    expect(calls.n).toBe(2);
    expect(find(wrapper, "section-estimated").findAll('[data-test="estimated-row"]')).toHaveLength(0);
    expect(find(wrapper, "count-estimated").text()).toContain("0");
    expect(find(wrapper, "save-error").exists()).toBe(false);
  });

  it("says when accepting failed", async () => {
    serveQuality(QUALITY);
    server.use(
      http.put("/api/overrides/:hqId", () =>
        HttpResponse.json({ detail: "not_found", message: "Category not found" }, { status: 404 }),
      ),
    );
    const wrapper = await mountPage();
    await find(wrapper, "accept").trigger("click");
    await settled();
    expect(find(wrapper, "save-error").exists()).toBe(true);
  });

  it("lists receipts that don't add up with a link to each", async () => {
    serveQuality({
      ...QUALITY,
      unreconciled: [
        { id: 7, purchased_at: "2026-11-10T12:00:00Z", store: "AH Zuid", total_cents: 1250, diff_cents: -30 },
      ],
    });
    const wrapper = await mountPage();
    const row = find(wrapper, "unreconciled-row");
    expect(row.find("a").attributes("href")).toBe("/receipts/7");
    expect(row.text()).toContain("Receipt of 10 Nov 2026");
    expect(row.text()).toContain("AH Zuid");
    expect(row.text()).toContain("€ 0,30 off");
  });

  it("shows the notes of the last sync and when it was", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    expect(find(wrapper, "warning-row").text()).toMatch(/receipt\.gql\.2.*address.*\b2\b/);
    expect(find(wrapper, "last-sync").text()).toContain("Last sync:");
  });

  it("shows the state of the AH range", async () => {
    serveQuality(QUALITY);
    const wrapper = await mountPage();
    expect(find(wrapper, "catalogue-status").text()).toContain("AH range:");
  });

  it("shows empty states for a user without problems", async () => {
    serveQuality({
      unparsed: [],
      uncategorized: [],
      estimated: [],
      unreconciled: [],
      sync_warnings: [],
      last_sync_at: null,
    });
    const wrapper = await mountPage();
    expect(wrapper.findAll('[data-test="section-empty"]')).toHaveLength(5);
    expect(wrapper.findAll("details[open]")).toHaveLength(0);
    expect(find(wrapper, "last-sync").text()).toContain("No sync");
  });

  it("says when the page could not be loaded", async () => {
    server.use(
      http.get("/api/data-quality", () => HttpResponse.json({ detail: "x", message: "x" }, { status: 500 })),
    );
    const wrapper = await mountPage();
    expect(find(wrapper, "load-error").exists()).toBe(true);
    expect(find(wrapper, "counts").exists()).toBe(false);
  });

  it("works on the mock API's own data", async () => {
    const wrapper = await mountPage();
    expect(find(wrapper, "count-unparsed").text()).toContain("1");
    expect(find(wrapper, "count-unreconciled").text()).toContain("1");
  });
});
