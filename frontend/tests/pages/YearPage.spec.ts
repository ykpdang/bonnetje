import { afterEach, describe, expect, it } from "vitest";
import { todayAmsterdam } from "../../src/lib/periods";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { YearReview } from "../../src/api/types";
import YearPage from "../../src/pages/YearPage.vue";

const mounted: VueWrapper[] = [];

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
});

const press = (key: string, init: KeyboardEventInit = {}) =>
  document.body.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init }));

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(YearPage, { global: { plugins: [router, i18n] } });
  mounted.push(wrapper);
  await settled();
  return { wrapper, router };
}

const stat = (w: VueWrapper, label: string) =>
  w.findAll('[data-test="year-stat"]').find((s) => s.text().startsWith(label))!;
const panel = (w: VueWrapper, name: string) => w.find(`[data-test="year-${name}"]`);

describe("YearPage", () => {
  it("sums up the year with a comparison to the year before", async () => {
    const { wrapper } = await mountAt("/year?scope=me&period=year&date=2026-01-01");
    expect(wrapper.find("h1").text()).toBe("Year review 2026");
    // Receipts 1, 3 and 5 are Anna's in 2026; receipt 6 is from 2025.
    expect(stat(wrapper, "Spent").text()).toContain("€ 40,30");
    expect(stat(wrapper, "Spent").text()).toContain("€ 5,67 in 2025");
    expect(stat(wrapper, "Receipts").text()).toContain("3");
    expect(stat(wrapper, "Average receipt").text()).toContain("€ 13,43");
    expect(stat(wrapper, "Bonus saved").text()).toContain("€ 2,50");
    expect(stat(wrapper, "Statiegeld paid").text()).toContain("€ 0,75");
  });

  it("links months, products and categories", async () => {
    const { wrapper } = await mountAt("/year?scope=me&period=year&date=2026-05-01");
    const months = panel(wrapper, "months").findAll("a");
    expect(months).toHaveLength(12);
    expect(months[10].text()).toContain("November");
    expect(months[10].text()).toContain("€ 27,40");
    expect(months[10].attributes("href")).toBe("/?scope=me&period=month&date=2026-11-01");

    const top = panel(wrapper, "top-spend").findAll("a");
    expect(top[0].text()).toContain("AH Jonge kaas");
    expect(top[0].attributes("href")).toBe("/products/1002?scope=me");
    expect(panel(wrapper, "top-count").text()).toContain("3 times");

    const dairy = panel(wrapper, "categories").findAll("a").find((a) => a.text().includes("Zuivel"))!;
    expect(dairy.attributes("href")).toBe("/products?scope=me&group=group:dairy&from=2026-01-01&to=2026-12-31");
  });

  it("shows price rises and shopping habits", async () => {
    const { wrapper } = await mountAt("/year?scope=me&period=year&date=2026-01-01");
    expect(panel(wrapper, "rises").text()).toContain("No price rises found this year.");
    // All three of Anna's 2026 receipts were on a Monday or Tuesday at 11:00 Amsterdam time.
    expect(panel(wrapper, "habits").text()).toContain("Busiest hour: 11:00–12:00");

    const review = (await (await fetch("/api/year-review?scope=me&year=2026")).json()) as YearReview;
    server.use(
      http.get("/api/year-review", () =>
        HttpResponse.json({
          ...review,
          price_rises: [
            {
              webshop_id: 1002,
              title: "AH Jonge kaas",
              unit: "kg",
              before_cents: 998,
              now_cents: 1198,
              change: 0.2,
              first_bought: "2026-01-10",
              last_bought: "2026-11-17",
            },
          ],
        }),
      ),
    );
    const again = await mountAt("/year?scope=me&period=year&date=2026-01-01");
    const rise = panel(again.wrapper, "rises").find("a");
    expect(rise.text()).toContain("€ 9,98/kg → € 11,98/kg");
    expect(rise.text()).toContain("▲ 20%");
    expect(rise.attributes("href")).toBe("/products/1002?scope=me");
  });

  it("moves between years", async () => {
    const { wrapper, router } = await mountAt(`/year?scope=household:${HOUSEHOLD_ID}&period=year&date=2026-01-01`);
    await wrapper.find('[data-test="year-previous"]').trigger("click");
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ period: "year", date: "2025-01-01" });
    expect(wrapper.find("h1").text()).toBe("Year review 2025");
    expect(stat(wrapper, "Spent").text()).toContain("€ 5,67");
  });

  it("moves between years with the arrow keys and goes to the current year with t", async () => {
    const { router } = await mountAt("/year?scope=me&period=year&date=2024-01-01");
    press("ArrowLeft");
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ period: "year", date: "2023-01-01" });
    press("ArrowRight");
    await settled();
    press("ArrowRight");
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ date: "2025-01-01" });
    press("t");
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ period: "year", date: `${todayAmsterdam().slice(0, 4)}-01-01` });
  });

  it("ignores the keys while typing and while a dialog is open", async () => {
    const { router } = await mountAt("/year?scope=me&period=year&date=2024-01-01");
    const input = document.body.appendChild(document.createElement("input"));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
    const dialog = document.body.appendChild(document.createElement("div"));
    dialog.setAttribute("role", "dialog");
    press("ArrowLeft");
    await settled();
    input.remove();
    dialog.remove();
    expect(router.currentRoute.value.query.date).toBe("2024-01-01");
  });

  it("says when a year has no receipts", async () => {
    const { wrapper } = await mountAt("/year?scope=me&period=year&date=2020-01-01");
    expect(wrapper.find('[data-test="year-empty"]').text()).toBe("No receipts in 2020.");
  });
});
