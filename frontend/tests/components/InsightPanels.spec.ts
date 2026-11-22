import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import DepositsPanel from "../../src/components/DepositsPanel.vue";
import InflationPanel from "../../src/components/InflationPanel.vue";

async function mountWith(component: object, props: Record<string, unknown>) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/");
  await router.isReady();
  const wrapper = mount(component, { props, global: { plugins: [router, i18n] } });
  await settled();
  return wrapper;
}

describe("InflationPanel", () => {
  it("says how much more the basket costs and lists what moved it", async () => {
    const wrapper = await mountWith(InflationPanel, { scope: "me", kind: "month", date: "2026-11-01" });
    expect(wrapper.find('[data-test="inflation-headline"]').text()).toBe(
      "Your groceries cost 6.2% more than a year ago.",
    );
    expect(wrapper.text()).toContain("Shelf prices of 14 products you bought in both periods, 22 Aug");
    expect(wrapper.text()).toContain("Bonus and how much you buy do not count.");
    const rows = wrapper.findAll('[data-test="inflation-row"]');
    expect(rows[0].text()).toContain("AH Jonge kaas");
    expect(rows[0].text()).toContain("€ 9,98/kg → € 11,98/kg");
    expect(rows[0].text()).toContain("▲ 20%");
    expect(rows[0].find("a").attributes("href")).toBe("/products/1002?scope=me");
  });

  it("shows nothing when the basket is too small", async () => {
    server.use(http.get("/api/inflation", () => HttpResponse.json(null)));
    const wrapper = await mountWith(InflationPanel, { scope: "me", kind: "year", date: "2026-01-01" });
    expect(wrapper.find('[data-test="inflation"]').exists()).toBe(false);
  });
});

describe("DepositsPanel", () => {
  it("shows paid and returned deposits and what is still out", async () => {
    const wrapper = await mountWith(DepositsPanel, { scope: "me", from: "2026-11-01", to: "2026-11-30" });
    expect(wrapper.find('[data-test="deposits-paid"]').text()).toBe("€ 0,50");
    expect(wrapper.find('[data-test="deposits-returned"]').text()).toBe("€ 0,50");
    // October's € 0,25 is still out.
    expect(wrapper.find('[data-test="deposits-balance"]').text()).toContain("€ 0,25");
    expect(wrapper.text()).toContain("Returns are counted from 1 Oct 2026");
  });

  it("counts both members of a household", async () => {
    const wrapper = await mountWith(DepositsPanel, {
      scope: `household:${HOUSEHOLD_ID}`,
      from: "2026-10-01",
      to: "2026-11-30",
    });
    expect(wrapper.find('[data-test="deposits-paid"]').text()).toBe("€ 0,75");
  });

  it("explains when returns are not known yet", async () => {
    server.use(
      http.get("/api/deposits", () =>
        HttpResponse.json({ paid_cents: 40, returned_cents: 0, balance_cents: null, tracked_since: null }),
      ),
    );
    const wrapper = await mountWith(DepositsPanel, { scope: "me", from: "2026-11-01", to: "2026-11-30" });
    expect(wrapper.find('[data-test="deposits-returned"]').text()).toBe("—");
    expect(wrapper.find('[data-test="deposits-balance"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("Returned bottles show up once your receipts list how you paid.");
  });

  it("is hidden without any deposits", async () => {
    const wrapper = await mountWith(DepositsPanel, { scope: "me", from: "2025-01-01", to: "2025-01-31" });
    expect(wrapper.find('[data-test="deposits"]').exists()).toBe(false);
  });
});
