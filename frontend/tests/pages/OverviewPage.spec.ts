import { describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { held, settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { AhAccount, Finding } from "../../src/api/types";
import EChart from "../../src/components/EChart.vue";
import OverviewPage from "../../src/pages/OverviewPage.vue";
import { todayAmsterdam } from "../../src/lib/periods";

const HOUSEHOLD = `household:${HOUSEHOLD_ID}`;
const DAY_MS = 86_400_000;

async function mountAt(path: string, attach = false) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(OverviewPage, {
    global: { plugins: [router, i18n], stubs: { EChart: true } },
    attachTo: attach ? document.body : undefined,
  });
  await settled();
  return { wrapper, router };
}

/** Parse "€ 13,56" or "€ -0,05" into cents. */
function cents(text: string): number {
  const match = text.match(/€\s*(-?)([\d.]+),(\d{2})/);
  if (!match) throw new Error(`no amount in "${text}"`);
  const value = Number(match[2].replace(/\./g, "")) * 100 + Number(match[3]);
  return match[1] ? -value : value;
}

const rows = (w: VueWrapper) => w.findAll('[data-test="bucket"]');
const rowLabels = (w: VueWrapper) => rows(w).map((r) => r.find("[title]").text());

function tile(w: VueWrapper, label: string) {
  const found = w.findAll('[data-test="stat"]').find((t) => t.text().startsWith(label));
  if (!found) throw new Error(`no tile "${label}"`);
  return found;
}

/** Show the spending per category in the chart, which the Spent number picks. */
async function showHistory(w: VueWrapper) {
  await tile(w, "Spent").trigger("click");
}

interface LineOption {
  xAxis: { data: string[] };
  series: { name: string; data: (number | null)[]; lineStyle: { type?: string } }[];
}

/** Answer /api/ah-account with the viewer's account, synced just now unless the patch says otherwise. */
function account(patch: Partial<AhAccount>) {
  const base = { ...fixtures.ahAccounts[fixtures.viewer!], last_sync_at: new Date().toISOString() };
  server.use(http.get("/api/ah-account", () => HttpResponse.json({ ...base, ...patch })));
}

describe("OverviewPage", () => {
  it("renders the November total and category rows that add up to it", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const spent = tile(wrapper, "Spent");
    expect(spent.text()).toContain("€ 27,40");
    const sum = rows(wrapper).reduce((acc, r) => acc + cents(r.text()), 0);
    expect(sum).toBe(2740);
    expect(rowLabels(wrapper)).toContain("Zuivel");
  });

  it("adds up in household scope, including deposit, stamps and adjustment rows", async () => {
    const { wrapper } = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    expect(tile(wrapper, "Spent").text()).toContain("€ 38,92");
    const sum = rows(wrapper).reduce((acc, r) => acc + cents(r.text()), 0);
    expect(sum).toBe(3892);
    expect(rowLabels(wrapper)).toEqual(expect.arrayContaining(["Statiegeld", "Adjustments"]));
  });

  it("drills into a group and back with the breadcrumb", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const dairy = rows(wrapper).find((r) => r.text().includes("Zuivel"))!;
    await dairy.find("button").trigger("click");
    expect(rowLabels(wrapper).sort()).toEqual(["Kaas", "Melk"]);
    const crumbs = wrapper.find('[data-test="breadcrumb"]');
    expect(crumbs.text()).toContain("Zuivel");
    await crumbs.find("button").trigger("click");
    expect(rowLabels(wrapper)).toContain("Zuivel");
    expect(wrapper.find('[data-test="breadcrumb"]').exists()).toBe(false);
  });

  it("links products at the deepest level", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const bread = rows(wrapper).find((r) => r.text().includes("Brood, gebak"))!;
    await bread.find("button").trigger("click");
    const brood = rows(wrapper).find((r) => r.text().includes("Brood"))!;
    await brood.find("button").trigger("click");
    const link = rows(wrapper).find((r) => r.text().includes("AH Volkoren brood"))!.find("a");
    expect(link.attributes("href")).toContain("/products/3001");
  });

  it("shows — for the same period last year when history starts in October", async () => {
    server.use(
      http.get("/api/summary", () =>
        HttpResponse.json({ first_purchase_at: "2026-10-01T10:00:00Z", receipt_count: 4 }),
      ),
    );
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const lastYear = tile(wrapper, "vs same period last year");
    expect(lastYear.text()).toContain("—");
    expect(lastYear.text()).not.toContain("€");
    expect(tile(wrapper, "vs previous period").text()).toContain("▲");
  });

  it("shows the per-member split in household scope only", async () => {
    const household = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    const split = household.wrapper.find('[data-test="members"]');
    expect(split.exists()).toBe(true);
    expect(split.text()).toContain("Anna");
    expect(split.text()).toContain("€ 27,40");
    expect(split.text()).toContain("Ben");
    expect(split.text()).toContain("€ 11,52");

    const me = await mountAt("/?scope=me&period=month&date=2026-11-21");
    expect(me.wrapper.find('[data-test="members"]').exists()).toBe(false);
  });

  it("renders a price rise finding that links to its product", async () => {
    const finding: Finding = {
      kind: "price_rise",
      webshop_id: 1001,
      title: "AH Biologisch Halfvolle melk",
      unit: "item",
      before_cents: 195,
      now_cents: 215,
      months_high: 12,
      yearly_extra_cents: 1040,
      before_size: null,
      now_size: null,
      now_pack_cents: null,
    };
    server.use(http.get("/api/anomalies", () => HttpResponse.json([finding])));
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const findings = wrapper.find('[data-test="findings"]');
    expect(findings.text()).toContain("AH Biologisch Halfvolle melk: € 1,95 → € 2,15 (+10%), highest in a year.");
    expect(findings.find("a").attributes("href")).toContain("/products/1001");
  });

  it("links a switch to both products", async () => {
    const finding = fixtures.anomalies.find((f) => f.kind === "switched")!;
    server.use(http.get("/api/anomalies", () => HttpResponse.json([finding])));
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const links = wrapper.findAll('[data-test="switched-links"] a');
    expect(links.map((a) => [a.text(), a.attributes("href")])).toEqual([
      ["Arla Halfvolle melk", "/products/9001?scope=me"],
      ["AH Halfvolle melk", "/products/1001?scope=me"],
    ]);
    expect(wrapper.find('[data-test="switched-links"]').text()).toMatch(/Arla Halfvolle melk.*AH Halfvolle melk/);
  });

  it("links a spend finding to the period's receipts", async () => {
    const finding = fixtures.anomalies.find((f) => f.kind === "spend_up")!;
    server.use(http.get("/api/anomalies", () => HttpResponse.json([finding])));
    const { wrapper } = await mountAt("/?scope=me&period=month&date=2026-11-21");
    expect(wrapper.find('[data-test="findings"] a').attributes("href")).toBe(
      "/receipts?scope=me&period=month&date=2026-11-01&excluded=counted",
    );
  });

  it("links a category spike to the category's products in the finding's period", async () => {
    const finding = fixtures.anomalies.find((f) => f.kind === "category_spike")!;
    server.use(
      http.get("/api/anomalies", ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("period") === "month" ? [finding] : []),
      ),
    );
    // A week's page shows the month's spike under This month; it links to the whole month.
    const { wrapper } = await mountAt("/?period=week&date=2026-11-18");
    expect(wrapper.find('[data-test="findings"] a').attributes("href")).toBe(
      "/products?scope=me&group=group:dairy&from=2026-11-01&to=2026-11-30",
    );
  });

  it("links product findings to their product", async () => {
    server.use(http.get("/api/anomalies", () => HttpResponse.json(fixtures.anomalies)));
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const hrefs = wrapper.findAll('[data-test="findings"] li > a').map((a) => a.attributes("href"));
    expect(hrefs).toEqual(
      expect.arrayContaining(["/products/1002?scope=me", "/products/3001?scope=me", "/products/4001?scope=me"]),
    );
  });

  describe("the numbers above the chart", () => {
    it("are toggle buttons; the previous period is picked first and draws the running totals", async () => {
      const { wrapper } = await mountAt("/?scope=me&period=month&date=2026-10-15");
      const stats = wrapper.findAll('[data-test="stat"]');
      expect(stats.every((s) => s.element.tagName === "BUTTON")).toBe(true);
      expect(tile(wrapper, "vs previous period").attributes("aria-pressed")).toBe("true");
      expect(tile(wrapper, "Spent").attributes("aria-pressed")).toBe("false");

      const option = wrapper.findComponent(EChart).props("option") as unknown as LineOption;
      expect(option.xAxis.data).toHaveLength(31);
      const [base, current] = option.series;
      expect(base.name).toBe("September 2026");
      expect(base.lineStyle.type).toBe("dashed");
      expect(current.name).toBe("October 2026");
      // The running total ends at the month's total.
      expect(Math.round(current.data.at(-1)! * 100)).toBe(1290);
      expect(current.data.every((x, i) => i === 0 || x! >= current.data[i - 1]!)).toBe(true);
    });

    it("switch the chart to the spending per category and back", async () => {
      const { wrapper } = await mountAt("/?scope=me&period=month&date=2026-11-21");
      await showHistory(wrapper);
      expect(tile(wrapper, "Spent").attributes("aria-pressed")).toBe("true");
      expect(wrapper.find('[data-test="history-chart"]').exists()).toBe(true);
      await tile(wrapper, "vs same period last year").trigger("click");
      expect(wrapper.find('[data-test="history-chart"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="cumulative-chart"]').exists()).toBe(true);
    });

    it("stops the running total at today and says there is nothing to compare with before the first purchase", async () => {
      server.use(
        http.get("/api/summary", () =>
          HttpResponse.json({ first_purchase_at: "2026-11-02T10:00:00Z", receipt_count: 4 }),
        ),
      );
      const today = todayAmsterdam();
      const { wrapper } = await mountAt(`/?scope=me&period=month&date=${today}`);
      const option = wrapper.findComponent(EChart).props("option") as unknown as LineOption;
      // Only the current line: the month before starts before the first purchase.
      expect(option.series).toHaveLength(1);
      expect(wrapper.find('[data-test="summary"]').text()).toContain("There is no earlier spending to compare with.");
      const day = Number(today.slice(8));
      const shown = option.series[0].data;
      expect(shown.slice(0, day).every((x) => x !== null)).toBe(true);
      expect(shown.slice(day).every((x) => x === null)).toBe(true);
    });

    it("fall back to the previous period when a range has no averages", async () => {
      const { wrapper, router } = await mountAt("/?scope=me&period=month&date=2026-11-21");
      await tile(wrapper, "vs 6-period average").trigger("click");
      expect((wrapper.findComponent(EChart).props("option") as unknown as LineOption).series[0].name).toBe(
        "Average of the 6 periods before",
      );
      await router.push("/?scope=me&period=range&from=2026-11-01&to=2026-11-30");
      await settled();
      expect(tile(wrapper, "vs previous period").attributes("aria-pressed")).toBe("true");
    });
  });

  it("lists the top products by spend or by how often they were bought", async () => {
    const { wrapper } = await mountAt("/?scope=me&period=month&date=2026-11-21");
    const card = () => wrapper.find('[data-test="top-products"]');
    const amounts = card().findAll('[data-test="top-product"]').map((r) => cents(r.text()));
    expect(amounts.length).toBeGreaterThan(1);
    expect([...amounts].sort((a, b) => b - a)).toEqual(amounts);
    expect(card().find('[data-test="top-product"] a').attributes("href")).toMatch(/^\/products\/\d+\?scope=me$/);
    expect(card().find('[data-test="top-by-spend"]').attributes("aria-pressed")).toBe("true");

    await card().find('[data-test="top-by-count"]').trigger("click");
    const counts = card()
      .findAll('[data-test="top-product"]')
      .map((r) => Number(r.text().match(/(\d+) purchases?/)![1]));
    expect([...counts].sort((a, b) => b - a)).toEqual(counts);
    expect(card().find('[data-test="top-by-count"]').attributes("aria-pressed")).toBe("true");
    const all = card().findAll("a").find((a) => a.text().startsWith("All products in this period"))!;
    expect(all.attributes("href")).toBe("/products?scope=me&from=2026-11-01&to=2026-11-30");
  });

  const chartOption = (wrapper: VueWrapper) =>
    wrapper.findComponent(EChart).props("option") as unknown as {
      xAxis: { data: string[] };
      series: { name: string }[];
    };

  it("opens a bar's receipts when its period label is clicked", async () => {
    const { wrapper, router } = await mountAt("/?scope=me&period=month&date=2026-11-21");
    await showHistory(wrapper);
    const label = chartOption(wrapper).xAxis.data[11];
    wrapper.findComponent(EChart).vm.$emit("click", { componentType: "xAxis", value: label });
    // The receipts page loads lazily, so the navigation ends a little later.
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/receipts"));
    expect(router.currentRoute.value.query).toEqual({ scope: "me", period: "month", date: "2026-10-01", excluded: "counted" });
  });

  it("opens a bar segment's category in the Products tab for that bar's period", async () => {
    const { wrapper, router } = await mountAt("/?scope=me&period=month&date=2026-11-21");
    await showHistory(wrapper);
    const seriesIndex = chartOption(wrapper).series.findIndex((s) => s.name === "Zuivel");
    expect(seriesIndex).toBeGreaterThanOrEqual(0);
    wrapper.findComponent(EChart).vm.$emit("click", { componentType: "series", seriesIndex, dataIndex: 11 });
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/products"));
    expect(router.currentRoute.value.query).toEqual({
      scope: "me",
      group: "group:dairy",
      from: "2026-10-01",
      to: "2026-10-31",
    });
  });

  it("does nothing for a segment that is no single category", async () => {
    const { wrapper, router } = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    await showHistory(wrapper);
    const seriesIndex = chartOption(wrapper).series.findIndex((s) => s.name === "Statiegeld");
    expect(seriesIndex).toBeGreaterThanOrEqual(0);
    wrapper.findComponent(EChart).vm.$emit("click", { componentType: "series", seriesIndex, dataIndex: 12 });
    await settled();
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("opens a range bar's receipts as a range of its days", async () => {
    const { wrapper, router } = await mountAt("/?period=range&from=2026-11-01&to=2026-11-30");
    await showHistory(wrapper);
    wrapper.findComponent(EChart).vm.$emit("click", { componentType: "xAxis", value: chartOption(wrapper).xAxis.data[2] });
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/receipts"));
    expect(router.currentRoute.value.query).toEqual({
      scope: "me",
      period: "range",
      from: "2026-11-03",
      to: "2026-11-03",
      excluded: "counted",
    });
  });

  it("links the opened drill-down level to its products in the period", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const dairy = rows(wrapper).find((r) => r.text().includes("Zuivel"))!;
    await dairy.find("button").trigger("click");
    const link = wrapper.find('[data-test="drill-products"]');
    expect(link.text()).toBe("Products in Zuivel");
    expect(link.attributes("href")).toBe("/products?scope=me&group=group:dairy&from=2026-11-01&to=2026-11-30");
    const cheese = rows(wrapper).find((r) => r.text().includes("Kaas"))!;
    await cheese.find("button").trigger("click");
    expect(wrapper.find('[data-test="drill-products"]').attributes("href")).toBe(
      "/products?scope=me&group=group:dairy&taxonomy=12&from=2026-11-01&to=2026-11-30",
    );
  });

  it("shows the week's findings, then the rest of the month's under This month", async () => {
    const spend = fixtures.anomalies.find((f) => f.kind === "spend_up")!;
    const rise = fixtures.anomalies.find((f) => f.kind === "price_rise")!;
    const regular = fixtures.anomalies.find((f) => f.kind === "new_regular")!;
    const asked: string[] = [];
    server.use(
      http.get("/api/anomalies", ({ request }) => {
        const params = new URL(request.url).searchParams;
        asked.push(`${params.get("period")} ${params.get("date")}`);
        return HttpResponse.json(params.get("period") === "week" ? [rise] : [spend, rise, regular]);
      }),
    );
    // Week 44 of 2026 runs from Monday 26 October to Sunday 1 November; most of it is in October.
    const { wrapper } = await mountAt("/?period=week&date=2026-10-28");
    const findings = wrapper.find('[data-test="findings"]');
    const sections = findings.findAll("section");

    expect(asked.sort()).toEqual(["month 2026-10-01", "week 2026-10-26"]);
    expect(sections).toHaveLength(2);
    expect(sections[0].findAll("li").map((li) => li.text())).toEqual([expect.stringContaining("AH Jonge kaas")]);
    expect(sections[1].find("h3").text()).toBe("This month");
    expect(sections[1].findAll("li").map((li) => li.text())).toEqual([
      expect.stringContaining("in October"),
      expect.stringContaining("New regular: Lays chips"),
    ]);
  });

  it("shows only the month's findings under This month when the week has none", async () => {
    const regular = fixtures.anomalies.find((f) => f.kind === "new_regular")!;
    server.use(
      http.get("/api/anomalies", ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("period") === "week" ? [] : [regular]),
      ),
    );
    const { wrapper } = await mountAt("/?period=week&date=2026-11-18");
    const findings = wrapper.find('[data-test="findings"]');
    expect(findings.text()).toContain("Nothing unusual this period.");
    expect(findings.text()).toContain("This month");
    expect(findings.text()).toContain("New regular: Lays chips");
  });

  it("shows an empty state for an unlinked user without receipts", async () => {
    account({ status: "not_linked", last_sync_at: null });
    server.use(
      http.get("/api/summary", () => HttpResponse.json({ first_purchase_at: null, receipt_count: 0 })),
      http.get("/api/lines", () => HttpResponse.json([])),
      http.get("/api/receipts", () => HttpResponse.json([])),
      http.get("/api/anomalies", () => HttpResponse.json([])),
    );
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const action = wrapper.findAll("a").find((a) => a.attributes("href") === "/settings");
    expect(action).toBeDefined();
    expect(wrapper.text()).toContain("Link your AH account");
    expect(wrapper.text()).not.toContain("NaN");
  });

  it("warns when the AH login must be linked again", async () => {
    account({ status: "needs_relink" });
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const banner = wrapper.find('[role="alert"]');
    expect(banner.exists()).toBe(true);
    expect(banner.find("a").attributes("href")).toBe("/settings");
  });

  it("shows a sync warning as information", async () => {
    account({ last_sync_warning: "Some AH fields were missing", last_sync_error: null });
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const banner = wrapper.find('[role="status"]');
    expect(banner.text()).toContain("Some AH fields were missing");
    expect(banner.find("a").attributes("href")).toBe("/settings");
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  });

  it("warns about a sync error", async () => {
    account({ last_sync_error: "AH returned 500", last_sync_warning: "ignored" });
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const banner = wrapper.find('[role="alert"]');
    expect(banner.text()).toContain("AH returned 500");
    expect(banner.find("a").attributes("href")).toBe("/settings");
    expect(wrapper.text()).not.toContain("ignored");
  });

  it("warns when the last successful sync is old", async () => {
    account({ last_sync_at: new Date(Date.now() - 5 * DAY_MS - 1000).toISOString() });
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const banner = wrapper.find('[role="alert"]');
    expect(banner.text()).toContain("Last successful sync was 5 days ago");
    expect(banner.find("a").attributes("href")).toBe("/settings");
  });

  it("links the Unknown row to the categories page", async () => {
    const { wrapper } = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    const unknown = rows(wrapper).find((r) => r.text().includes("Unknown"))!;
    const fix = unknown.findAll("a").find((a) => a.attributes("href") === "/categories");
    expect(fix).toBeDefined();
  });

  it("refetches on a period change but not when drilling", async () => {
    let calls = 0;
    server.use(
      http.get("/api/lines", () => {
        calls++;
      }),
    );
    const { wrapper, router } = await mountAt("/?period=month&date=2026-11-21");
    expect(calls).toBe(1);
    await rows(wrapper).find((r) => r.text().includes("Zuivel"))!.find("button").trigger("click");
    await settled();
    expect(calls).toBe(1);
    await router.push("/?period=week&date=2026-11-21");
    await settled();
    expect(calls).toBe(2);
    await wrapper.find(`[aria-label="Previous period"]`).trigger("click");
    await settled();
    expect(calls).toBe(3);
  });

  it("dims the old numbers and says so while another period loads", async () => {
    const { wrapper, router } = await mountAt("/?period=month&date=2026-11-21");
    const content = () => wrapper.find('[data-test="content"]');
    expect(content().attributes("aria-busy")).toBe("false");

    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    server.use(
      http.get("/api/lines", async () => {
        await held(gate);
      }),
    );
    await router.push("/?period=month&date=2026-10-15");
    await settled();
    expect(wrapper.find('[data-test="loading"]').text()).toBe("Loading…");
    expect(content().attributes("aria-busy")).toBe("true");

    release();
    await settled();
    expect(wrapper.find('[data-test="loading"]').exists()).toBe(false);
    expect(content().attributes("aria-busy")).toBe("false");
    expect(tile(wrapper, "Spent").text()).toContain("€ 12,90");
  });

  it("says unusual things are being checked while findings load", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    server.use(
      http.get("/api/anomalies", async () => {
        await held(gate);
        return HttpResponse.json([]);
      }),
    );
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const findings = () => wrapper.find('[data-test="findings"]');
    expect(findings().text()).toContain("Checking for unusual things…");
    expect(findings().text()).not.toContain("Nothing unusual");
    release();
    await settled();
    expect(findings().text()).toContain("Nothing unusual this period.");
  });

  it("says unusual things could not be checked when findings fail", async () => {
    server.use(http.get("/api/anomalies", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const findings = wrapper.find('[data-test="findings"]');
    expect(findings.text()).toContain("Could not check for unusual things");
    expect(findings.text()).not.toContain("Nothing unusual");
  });

  it("shows how often a product was bought", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    for (const name of ["Zuivel", "Melk", "Halfvolle melk"]) {
      await rows(wrapper).find((r) => r.text().includes(name))!.find("button").trigger("click");
    }
    const milk = rows(wrapper).find((r) => r.text().includes("AH Halfvolle melk"))!;
    expect(milk.text()).toContain("2 purchases");
    expect(milk.text()).toContain("€ 2,58");
  });

  it("stacks stamps and adjustment in the chart and keeps series colors apart", async () => {
    const { wrapper } = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    await showHistory(wrapper);
    const option = wrapper.findComponent(EChart).props("option") as {
      series: { name: string; itemStyle: { color: string }; data: number[] }[];
    };
    const names = option.series.map((s) => s.name);
    expect(names).toEqual(expect.arrayContaining(["Statiegeld", "Savings stamps", "Adjustments"]));
    const colors = option.series.map((s) => s.itemStyle.color);
    expect(new Set(colors).size).toBe(colors.length);
    const lastBar = option.series.reduce((sum, s) => sum + Math.round(s.data.at(-1)! * 100), 0);
    expect(lastBar).toBe(3892);
  });

  it("colors a category row the same as its chart series", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    await showHistory(wrapper);
    const option = wrapper.findComponent(EChart).props("option") as {
      series: { name: string; itemStyle: { color: string } }[];
    };
    const bread = option.series.find((s) => s.name === "Brood, gebak")!;
    const row = rows(wrapper).find((r) => r.text().includes("Brood, gebak"))!;
    expect(row.find('[aria-hidden="true"]').attributes("style")).toContain(bread.itemStyle.color);
  });

  it("makes drillable rows buttons that hold only inline content", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const buttons = rows(wrapper).flatMap((r) => r.findAll("button"));
    expect(buttons.length).toBeGreaterThan(0);
    for (const b of buttons) expect(b.find("div").exists()).toBe(false);
  });

  it("links an export of the period", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const link = wrapper.findAll("a").find((a) => a.attributes("href")?.startsWith("/api/export.csv"));
    expect(link?.attributes("href")).toBe("/api/export.csv?scope=me&from=2026-11-01&to=2026-11-30");
  });

  it("shows a custom range with two comparisons, day bars, no findings and its export", async () => {
    let anomalyRequests = 0;
    server.use(
      http.get("/api/anomalies", () => {
        anomalyRequests++;
        return HttpResponse.json([]);
      }),
    );
    const { wrapper } = await mountAt("/?period=range&from=2026-11-01&to=2026-11-30");
    expect(tile(wrapper, "Spent").text()).toContain("€ 27,40");
    const labels = wrapper.findAll('[data-test="stat"]').map((s) => s.text());
    expect(labels.some((l) => l.startsWith("vs previous period"))).toBe(true);
    expect(labels.some((l) => l.startsWith("vs same period last year"))).toBe(true);
    expect(labels.some((l) => l.includes("average"))).toBe(false);
    await showHistory(wrapper);
    const option = wrapper.findComponent(EChart).props("option") as { xAxis: { data: string[] } };
    expect(option.xAxis.data).toHaveLength(30);
    expect(option.xAxis.data[0].replace(/\s/g, " ")).toBe("1 Nov");
    expect(wrapper.find('[data-test="findings-range"]').exists()).toBe(true);
    expect(anomalyRequests).toBe(0);
    const link = wrapper.findAll("a").find((a) => a.attributes("href")?.startsWith("/api/export.csv"));
    expect(link?.attributes("href")).toBe("/api/export.csv?scope=me&from=2026-11-01&to=2026-11-30");
  });

  it("compares a range with the same number of days just before it", async () => {
    const requests: string[] = [];
    server.use(
      http.get("/api/receipts", ({ request }) => {
        const url = new URL(request.url);
        requests.push(`${url.searchParams.get("from")}..${url.searchParams.get("to")}`);
        return HttpResponse.json([]);
      }),
    );
    await mountAt("/?period=range&from=2026-11-03&to=2026-11-09");
    expect(requests).toContain("2025-11-03..2026-11-09");
  });

  describe("the user's own layout", () => {
    const shown = (w: VueWrapper) => w.findAll("[data-widget]").map((x) => x.attributes("data-widget"));
    const editorRows = (w: VueWrapper) => w.findAll('[data-test="editor-widget"]');
    const editorRow = (w: VueWrapper, id: string) => w.find(`[data-editor-widget="${id}"]`);
    const DEFAULT_SHOWN = ["summary", "categories", "top-products", "offers", "findings"];

    /** Answer GET /api/overview-layout with a saved layout. */
    function saved(widgets: { id: string; visible: boolean }[]) {
      server.use(http.get("/api/overview-layout", () => HttpResponse.json({ version: 1, widgets })));
    }

    it("shows a compact overview when nothing is saved", async () => {
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
      for (const hidden of ["heatmap", "budget", "inflation", "deposits", "saved", "year-review", "habits-line"]) {
        expect(wrapper.find(`[data-test="${hidden}"]`).exists()).toBe(false);
      }
      expect(wrapper.find('[data-test="insights-link"]').attributes("href")).toBe(
        "/insights?scope=me&period=month&date=2026-11-01",
      );
    });

    it("shows a saved layout in its order, without unknown widgets, with new ones added after it", async () => {
      saved([
        { id: "findings", visible: true },
        { id: "heatmap", visible: true },
        { id: "a-widget-from-later", visible: true },
        { id: "summary", visible: false },
        { id: "habits-line", visible: true },
      ]);
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      // The widgets the layout does not mention follow, as their default says.
      expect(shown(wrapper)).toEqual(["findings", "heatmap", "habits-line", "categories", "top-products", "offers"]);
      expect(wrapper.find('[data-test="summary"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="habits-line"]').text()).toContain("Take two halfvolle melk on your big shop");
      expect(wrapper.find('[data-test="habits-line"] a').attributes("href")).toBe(
        "/insights?scope=me&period=month&date=2026-11-01#habits",
      );
    });

    it("keeps the same layout for a household, with the household's data", async () => {
      saved([
        { id: "members", visible: true },
        { id: "summary", visible: false },
      ]);
      const { wrapper } = await mountAt(`/?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
      expect(shown(wrapper)[0]).toBe("members");
      expect(wrapper.find('[data-test="members"]').text()).toContain("Ben");
    });

    it("hides, moves and saves widgets, and keeps them on the next visit", async () => {
      const puts: unknown[] = [];
      server.use(
        http.put("/api/overview-layout", async ({ request }) => {
          puts.push(await request.clone().json());
          return undefined;
        }),
      );
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      expect(editorRows(wrapper)).toHaveLength(14);

      await editorRow(wrapper, "top-products").find('input[type="checkbox"]').setValue(false);
      expect(shown(wrapper)).not.toContain("top-products");
      await editorRow(wrapper, "heatmap").find('input[type="checkbox"]').setValue(true);
      const up = editorRow(wrapper, "findings").find('[data-test="move-up"]');
      expect(up.attributes("aria-label")).toBe("Move Unusual this period up");
      await up.trigger("click");
      await up.trigger("click");
      expect(shown(wrapper)).toEqual(["summary", "categories", "findings", "offers", "heatmap"]);
      expect(wrapper.find('[role="status"][aria-live="polite"]').text()).toMatch(/Unusual this period.*\b5\b.*\b14\b/);

      await wrapper.find('[data-test="editor-save"]').trigger("click");
      await settled();
      expect(wrapper.find('[data-test="overview-editor"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="layout-notice"]').text()).toContain("saved");
      expect(puts).toHaveLength(1);
      const body = puts[0] as { version: number; widgets: { id: string; visible: boolean }[] };
      expect(body.version).toBe(1);
      expect(body.widgets.map((w) => w.id).slice(0, 5)).toEqual(["excluded-note", "summary", "habits-line", "categories", "findings"]);
      expect(body.widgets.find((w) => w.id === "top-products")?.visible).toBe(false);

      wrapper.unmount();
      const again = await mountAt("/?period=month&date=2026-11-21");
      expect(shown(again.wrapper)).toEqual(["summary", "categories", "findings", "offers", "heatmap"]);
    });

    it("puts the old layout back on Cancel, and the focus on the button that opened the list", async () => {
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21", true);
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      expect(document.activeElement?.id).toBe("overview-editor-title");
      await editorRow(wrapper, "summary").find('input[type="checkbox"]').setValue(false);
      expect(shown(wrapper)).not.toContain("summary");
      await wrapper.find('[data-test="editor-cancel"]').trigger("click");
      await settled();
      expect(wrapper.find('[data-test="overview-editor"]').exists()).toBe(false);
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
      expect(document.activeElement?.getAttribute("data-test")).toBe("edit-overview");
    });

    it("resets to the default layout", async () => {
      saved([
        { id: "heatmap", visible: true },
        { id: "summary", visible: false },
      ]);
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      expect(shown(wrapper)[0]).toBe("heatmap");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      await wrapper.find('[data-test="editor-reset"]').trigger("click");
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
      expect(wrapper.find('[data-test="editor-notice"]').text()).toMatch(/default overview.*Save/);
      await wrapper.find('[data-test="editor-save"]').trigger("click");
      await settled();
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
    });

    it("keeps editing and says so when saving fails", async () => {
      server.use(http.put("/api/overview-layout", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      await wrapper.find('[data-test="editor-save"]').trigger("click");
      await settled();
      expect(wrapper.find('[data-test="editor-error"]').text()).toContain("Could not save");
      expect(wrapper.find('[data-test="overview-editor"]').exists()).toBe(true);
    });

    it("cannot move the first widget up or the last one down, and keeps the focus on a moved widget", async () => {
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21", true);
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      const rows = editorRows(wrapper);
      expect(rows[0].find('[data-test="move-up"]').attributes("disabled")).toBeDefined();
      expect(rows.at(-1)!.find('[data-test="move-down"]').attributes("disabled")).toBeDefined();
      // The second widget moves to the top; its up button is then off, so the focus goes to its down button.
      await rows[1].find('[data-test="move-up"]').trigger("click");
      await settled();
      expect(editorRows(wrapper)[0].attributes("data-editor-widget")).toBe("summary");
      expect(document.activeElement?.id).toBe("widget-summary-down");
    });

    it("shows the default layout and no way to edit it when the saved one cannot be loaded", async () => {
      server.use(http.get("/api/overview-layout", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
      expect(wrapper.find('[data-test="layout-error"]').text()).toContain("Could not load your saved overview");
      // Saving the default would overwrite the layout that exists on the server.
      expect(wrapper.find('[data-test="edit-overview"]').exists()).toBe(false);
    });

    it("can try again after the saved layout failed, and then edit", async () => {
      let fail = true;
      server.use(
        http.get("/api/overview-layout", () =>
          fail
            ? HttpResponse.json({ detail: "x" }, { status: 500 })
            : HttpResponse.json({ version: 1, widgets: [{ id: "heatmap", visible: true }] }),
        ),
      );
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      fail = false;
      await wrapper.find('[data-test="layout-retry"]').trigger("click");
      await settled();
      expect(wrapper.find('[data-test="layout-error"]').exists()).toBe(false);
      expect(shown(wrapper)[0]).toBe("heatmap");
      expect(wrapper.find('[data-test="edit-overview"]').exists()).toBe(true);
    });

    it("says it is loading while the saved layout loads", async () => {
      let release!: () => void;
      const gate = new Promise<void>((r) => (release = r));
      server.use(
        http.get("/api/overview-layout", async () => {
          await held(gate);
          return HttpResponse.json(null);
        }),
      );
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      expect(wrapper.find('[data-test="loading"]').text()).toBe("Loading…");
      release();
      await settled();
      expect(wrapper.find('[data-test="loading"]').exists()).toBe(false);
    });

    it("forgets the saved layout when the default is reset and saved", async () => {
      saved([{ id: "heatmap", visible: true }]);
      let deleted = 0;
      const puts: unknown[] = [];
      server.use(
        http.delete("/api/overview-layout", () => {
          deleted++;
          return new HttpResponse(null, { status: 204 });
        }),
        http.put("/api/overview-layout", async ({ request }) => {
          puts.push(await request.clone().json());
          return undefined;
        }),
      );
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      await wrapper.find('[data-test="editor-reset"]').trigger("click");
      await wrapper.find('[data-test="editor-save"]').trigger("click");
      await settled();
      expect(deleted).toBe(1);
      expect(puts).toHaveLength(0);
      expect(shown(wrapper)).toEqual(DEFAULT_SHOWN);
      // Resetting and then changing something saves a layout again.
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      await wrapper.find('[data-test="editor-reset"]').trigger("click");
      await editorRow(wrapper, "summary").find('input[type="checkbox"]').setValue(false);
      await wrapper.find('[data-test="editor-save"]').trigger("click");
      await settled();
      expect(deleted).toBe(1);
      expect(puts).toHaveLength(1);
    });

    it("wraps long widget names and keeps the arrows big enough to touch", async () => {
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      const row = editorRow(wrapper, "excluded-note");
      expect(row.find("label span").classes()).not.toContain("truncate");
      expect(row.find("label span").classes()).toContain("break-words");
      expect(row.find('[data-test="move-down"]').classes()).toContain("min-h-[44px]");
      expect(row.find('[data-test="move-down"]').classes()).toContain("min-w-[44px]");
    });

    it("keeps the notice elements in the page, so a screen reader announces their text", async () => {
      const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
      expect(wrapper.find('[data-test="layout-notice"]').text()).toBe("");
      await wrapper.find('[data-test="edit-overview"]').trigger("click");
      expect(wrapper.find('[data-test="editor-notice"]').attributes("role")).toBe("status");
      expect(wrapper.find('[data-test="editor-notice"]').text()).toBe("");
      await wrapper.find('[data-test="editor-reset"]').trigger("click");
      expect(wrapper.find('[data-test="editor-notice"]').text()).not.toBe("");
    });
  });
});
