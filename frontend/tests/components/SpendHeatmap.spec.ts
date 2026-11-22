import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { Receipt } from "../../src/api/types";
import SpendHeatmap from "../../src/components/SpendHeatmap.vue";
import { todayAmsterdam } from "../../src/lib/periods";

const receipt = (id: number, at: string, total: number): Receipt => ({
  id,
  user_id: "u",
  purchased_at: at,
  store: null,
  total_cents: total,
  discount_total_cents: 0,
  stamps_cents: 0,
  line_count: 1,
  excluded: false,
  tags: [],
});

/** Receipts in 2025 per scope; one huge shop on 20 December. */
const RECEIPTS: Record<string, Receipt[]> = {
  me: [
    receipt(1, "2025-03-04T10:00:00Z", 1000),
    receipt(2, "2025-03-04T16:00:00Z", 500),
    receipt(3, "2025-03-06T10:00:00Z", 1200),
    receipt(4, "2025-06-10T10:00:00Z", 1800),
    receipt(5, "2025-12-20T10:00:00Z", 60000),
  ],
  "household:h": [receipt(6, "2025-05-01T10:00:00Z", 700)],
};

function serve(requests: string[] = []) {
  server.use(
    http.get("/api/receipts", ({ request }) => {
      const p = new URL(request.url).searchParams;
      requests.push(`${p.get("scope")} ${p.get("from")}..${p.get("to")}`);
      return HttpResponse.json(RECEIPTS[p.get("scope") ?? ""] ?? []);
    }),
  );
}

async function mountHeatmap(scope = "me") {
  // Stub pages: the real ones are loaded on first visit, which makes the first test slow.
  const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
  router.push("/");
  await router.isReady();
  const wrapper = mount(SpendHeatmap, {
    props: { scope, from: "2025-01-01", to: "2025-12-31", year: 2025, title: "Day by day" },
    global: { plugins: [router, i18n] },
    attachTo: document.body,
  });
  await settled();
  return wrapper;
}

const day = (w: Awaited<ReturnType<typeof mountHeatmap>>, d: string) => w.find(`[data-day="${d}"]`);

describe("SpendHeatmap", () => {
  it("loads the scope's receipts of the days shown and totals them", async () => {
    const requests: string[] = [];
    serve(requests);
    const wrapper = await mountHeatmap();
    expect(requests).toEqual(["me 2025-01-01..2025-12-31"]);
    expect(wrapper.find('[data-test="heatmap-total"]').text()).toMatch(/€ 645,00.*2025/);
    // One column per week, Monday 30 December 2024 to Sunday 4 January 2026.
    expect(wrapper.findAll('[data-day$="-01-01"]')).toHaveLength(1);
    expect(wrapper.findAll("[data-day]")).toHaveLength(365);
  });

  it("shows a popover with date, amount, receipts and a link when a day is tapped", async () => {
    serve();
    const wrapper = await mountHeatmap();
    const links = wrapper.findAll('[data-test="heatmap-day"]');
    expect(links.map((a) => a.attributes("data-day"))).toEqual(["2025-03-04", "2025-03-06", "2025-06-10", "2025-12-20"]);
    const march = day(wrapper, "2025-03-04");
    expect(march.element.tagName).toBe("BUTTON");
    expect(march.attributes("aria-label")).toMatch(/4 Mar 2025.*€ 15,00.*\b2\b/);
    expect(wrapper.find('[data-test="heatmap-popover"]').exists()).toBe(false);

    await march.trigger("click");
    const popover = wrapper.find('[data-test="heatmap-popover"]');
    expect(popover.find('[data-test="heatmap-popover-day"]').text()).toBe("Tue 4 Mar 2025");
    expect(popover.find('[data-test="heatmap-popover-amount"]').text()).toBe("€ 15,00, 2 receipts");
    const link = popover.find('[data-test="heatmap-popover-link"]');
    expect(link.text()).toBe("View receipts");
    expect(link.attributes("href")).toBe("/receipts?scope=me&period=range&from=2025-03-04&to=2025-03-04&excluded=counted");
    expect(march.attributes("aria-expanded")).toBe("true");

    await march.trigger("keydown", { key: "Escape" });
    expect(wrapper.find('[data-test="heatmap-popover"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("opens the popover when a day is focused", async () => {
    serve();
    const wrapper = await mountHeatmap();
    (day(wrapper, "2025-06-10").element as HTMLElement).focus();
    await settled();
    expect(wrapper.find('[data-test="heatmap-popover-day"]').text()).toBe("Tue 10 Jun 2025");
    wrapper.unmount();
  });

  it("describes days without receipts", async () => {
    serve();
    const wrapper = await mountHeatmap();

    const quiet = day(wrapper, "2025-03-05");
    expect(quiet.element.tagName).toBe("SPAN");
    expect(quiet.attributes("aria-hidden")).toBe("true");
    expect(quiet.attributes("title")).toMatch(/5 Mar 2025.*no receipts/);
    expect(wrapper.find('[data-test="heatmap-grid"]').attributes("aria-label")?.replace(/\s/g, " ")).toBe(
      "Spending per day, 1 Jan – 31 Dec 2025",
    );
    wrapper.unmount();
  });

  it("colors days by rank, so the one huge shop does not flatten the rest", async () => {
    serve();
    const wrapper = await mountHeatmap();
    const level = (d: string) => day(wrapper, d).attributes("data-level");
    expect(["2025-03-06", "2025-03-04", "2025-06-10", "2025-12-20"].map(level)).toEqual(["1", "2", "3", "4"]);
    expect(level("2025-03-05")).toBe("0");
    expect(day(wrapper, "2025-03-06").attributes("style")).toContain("var(--color-heat-1)");
  });

  it("puts one day in the tab order and moves between days with the arrow keys", async () => {
    serve();
    const wrapper = await mountHeatmap();
    const focusable = wrapper.findAll('[data-test="heatmap-day"]').filter((a) => a.attributes("tabindex") === "0");
    expect(focusable.map((a) => a.attributes("data-day"))).toEqual(["2025-12-20"]);

    const march = day(wrapper, "2025-03-04");
    (march.element as HTMLElement).focus();
    await march.trigger("keydown", { key: "ArrowDown" });
    await settled();
    expect(document.activeElement?.getAttribute("data-day")).toBe("2025-03-06");
    expect(day(wrapper, "2025-03-06").attributes("tabindex")).toBe("0");

    await day(wrapper, "2025-03-06").trigger("keydown", { key: "ArrowRight" });
    await settled();
    expect(document.activeElement?.getAttribute("data-day")).toBe("2025-06-10");

    await day(wrapper, "2025-06-10").trigger("keydown", { key: "Home" });
    await settled();
    expect(document.activeElement?.getAttribute("data-day")).toBe("2025-03-04");
    wrapper.unmount();
  });

  it("follows the scope", async () => {
    const requests: string[] = [];
    serve(requests);
    const wrapper = await mountHeatmap();
    await wrapper.setProps({ scope: "household:h" });
    await settled();
    expect(requests).toEqual(["me 2025-01-01..2025-12-31", "household:h 2025-01-01..2025-12-31"]);
    const links = wrapper.findAll('[data-test="heatmap-day"]');
    expect(links.map((a) => a.attributes("data-day"))).toEqual(["2025-05-01"]);
    await links[0].trigger("click");
    expect(wrapper.find('[data-test="heatmap-popover-link"]').attributes("href")).toBe(
      "/receipts?scope=household:h&period=range&from=2025-05-01&to=2025-05-01&excluded=counted",
    );
    expect(wrapper.find('[data-test="heatmap-total"]').text()).toMatch(/€ 7,00.*2025/);
  });

  it("leaves out the days after today", async () => {
    serve();
    // Stub pages: the real ones are loaded on first visit, which makes the first test slow.
  const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
    router.push("/");
    await router.isReady();
    const wrapper = mount(SpendHeatmap, {
      props: { scope: "me", from: "2025-01-01", to: "2999-12-31", title: "Day by day" },
      global: { plugins: [router, i18n] },
    });
    await settled();
    const days = wrapper.findAll("[data-day]").map((d) => d.attributes("data-day"));
    expect(days.at(-1)).toBe(todayAmsterdam());
    expect(wrapper.find('[data-test="heatmap-total"]').text()).toContain("between 1 Jan 2025 and");
  });
});
