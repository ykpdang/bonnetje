import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { DEFAULT_HABITS } from "../../src/mocks/insights";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import type { Habits } from "../../src/api/types";
import InsightsPage from "../../src/pages/InsightsPage.vue";

const HOUSEHOLD = `household:${HOUSEHOLD_ID}`;

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  const wrapper = mount(InsightsPage, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
  await settled();
  return { wrapper, router };
}

describe("InsightsPage", () => {
  it("gathers the insight panels for a month", async () => {
    const { wrapper } = await mountAt("/insights?period=month&date=2026-11-21");
    for (const panel of ["habits", "findings", "budget", "inflation", "saved", "deposits", "year-review", "heatmap"]) {
      expect(wrapper.find(`[data-test="${panel}"]`).exists(), panel).toBe(true);
    }
    expect(wrapper.find('[data-test="budget"] h2').text()).toBe("Budget for November");
    expect(wrapper.find('[data-test="budget-headline"]').text()).toContain("(budget € 40)");
    expect(wrapper.find('[data-test="inflation-headline"]').text()).toContain("6.2% more");
    expect(wrapper.find('[data-test="deposits-balance"]').text()).toContain("€ 0,25");
    expect(wrapper.find('[data-test="year-review-link"]').attributes("href")).toBe(
      "/year?scope=me&period=year&date=2026-01-01",
    );
  });

  it("tells the habits in plain words, with links to the products", async () => {
    const { wrapper } = await mountAt("/insights?period=month&date=2026-11-21");
    const habits = wrapper.find('[data-test="habits"]');
    expect(habits.attributes("id")).toBe("habits");
    const staples = habits.find('[data-test="habits-staples"]');
    expect(staples.text()).toContain(
      "You bought halfvolle melk on 58 trips in the last 12 months, always one at a time, about every 5 days.",
    );
    expect(staples.text()).toContain("Take two on your big shop.");
    expect(staples.find("a").attributes("href")).toBe("/products/1001?scope=me");
    const followUps = habits.find('[data-test="habits-follow-ups"]').text();
    expect(followUps).toContain("After a big shop (€ 52 or more) you are back within 36 hours about 4 times in 10 (16 of 42).");
    expect(followUps).toContain("After other trips that is 6 in 10, so the big shop already saves you trips.");
    expect(followUps).toContain("Those trips cost € 23,43 on average.");
    expect(followUps).toContain("Usually for: Halfvolle melk");
    const rhythm = habits.find('[data-test="habits-rhythm"]').text();
    expect(rhythm).toContain("Your big shop is usually on Sunday (21 of 42).");
    expect(rhythm).toContain("You shop about 3.9 times a week, on 3.5 days, for € 96 a week.");
    expect(rhythm).toContain("A year earlier: 4.4 times a week on 4 days, € 105 a week.");
    const small = habits.find('[data-test="habits-small"]').text();
    expect(small).toContain("64 small trips (under € 15) in the last 12 months: € 603, 10% of your spend.");
    expect(small).toContain("That is 30% of your trips, about 1.2 a week.");
    expect(small).toContain("24% of it went on snacks, drinks and treats.");
    // The habits look at the 12 months up to the end of the month.
    expect(habits.text()).toContain("22 Nov 2025 to 21 Nov 2026");
  });

  it("asks for the habits up to the period's end, in Dutch too", async () => {
    const asked: string[] = [];
    server.use(
      http.get("/api/habits", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("date") ?? "");
        return undefined;
      }),
    );
    i18n.global.locale.value = "nl";
    const { wrapper } = await mountAt("/insights?period=month&date=2025-06-10");
    expect(asked).toEqual(["2025-06-30"]);
    expect(wrapper.find('[data-test="habits-staples"]').text()).toContain(
      "Op 58 keer boodschappen doen kocht je de afgelopen 12 maanden halfvolle melk, steeds één tegelijk, ongeveer elke 5 dagen.",
    );
    expect(wrapper.find('[data-test="habits-rhythm"]').text()).toContain("Je grote boodschap doe je meestal op zondag (21 van de 42).");
  });

  it("notes the receipts of the period that are left out of the numbers", async () => {
    server.use(
      http.get("/api/receipts", ({ request }) => {
        const only = new URL(request.url).searchParams.get("excluded") === "only";
        return HttpResponse.json(only ? [{ id: 1, total_cents: 1234 }] : []);
      }),
    );
    const { wrapper } = await mountAt("/insights?period=month&date=2026-11-21");
    expect(wrapper.find('[data-test="excluded-note"]').text()).toContain("€ 12,34");
    expect(wrapper.find('[data-test="excluded-note"] a').attributes("href")).toContain("excluded=only");
  });

  it("says when there is too little for habits", async () => {
    const empty: Habits = { ...DEFAULT_HABITS, staples: [], follow_ups: null, rhythm: null, small_trips: null };
    server.use(http.get("/api/habits", () => HttpResponse.json(empty)));
    const { wrapper } = await mountAt("/insights?period=month&date=2026-11-21");
    expect(wrapper.find('[data-test="habits-empty"]').text()).toContain("not enough receipts");
  });

  it("shows the pace of the week's month on a week, without prices", async () => {
    const paced: string[] = [];
    server.use(
      http.get("/api/budgets/pace", ({ request }) => {
        paced.push(new URL(request.url).searchParams.get("date") ?? "");
        return undefined;
      }),
    );
    const { wrapper } = await mountAt("/insights?period=week&date=2026-11-30");
    // Week 49 runs from 30 November to 6 December; its Thursday is in December.
    expect(paced).toEqual(["2026-12-01"]);
    expect(wrapper.find('[data-test="budget"] h2').text()).toBe("Budget for December");
    expect(wrapper.find('[data-test="inflation"]').exists()).toBe(false);
  });

  it("uses the household's budget in household scope", async () => {
    const { wrapper } = await mountAt(`/insights?scope=${HOUSEHOLD}&period=month&date=2026-11-21`);
    expect(wrapper.find('[data-test="budget-headline"]').text()).toMatch(/€ 56\b.*30 Nov.*budget € 50\b/);
  });

  it("has no budget on a year or range, and prices for a year only", async () => {
    const year = await mountAt("/insights?period=year&date=2025-03-01");
    expect(year.wrapper.find('[data-test="budget"]').exists()).toBe(false);
    expect(year.wrapper.find('[data-test="inflation"]').exists()).toBe(true);
    expect(year.wrapper.find('[data-test="year-review-link"]').attributes("href")).toBe(
      "/year?scope=me&period=year&date=2025-01-01",
    );

    const range = await mountAt("/insights?period=range&from=2026-11-01&to=2026-11-30");
    expect(range.wrapper.find('[data-test="budget"]').exists()).toBe(false);
    expect(range.wrapper.find('[data-test="inflation"]').exists()).toBe(false);
    expect(range.wrapper.find('[data-test="deposits"]').exists()).toBe(true);
    expect(range.wrapper.find('[data-test="findings-range"]').exists()).toBe(true);
  });

  it("shows the last twelve months of daily spending, and a year as its own days", async () => {
    const { wrapper } = await mountAt("/insights?scope=me&period=month&date=2026-10-15");
    const heatmap = wrapper.find('[data-test="heatmap"]');
    expect(heatmap.find("h2").text()).toContain("12 months");
    // October's end is a Saturday; the grid starts on the Monday 52 weeks before its week.
    expect(heatmap.find('[data-test="heatmap-total"]').text()).toContain("between 27 Oct 2025 and 31 Oct 2026");

    const year = await mountAt("/insights?scope=me&period=year&date=2025-03-01");
    expect(year.wrapper.find('[data-test="heatmap"] h2').text()).toBe("2025, day by day");
    expect(year.wrapper.find('[data-test="heatmap-total"]').text()).toContain("spent in 2025");
  });

  it("puts back the personal scope when the household is gone", async () => {
    const { router } = await mountAt("/insights?scope=household:00000000-0000-0000-0000-000000000000&period=month");
    await settled();
    expect(router.currentRoute.value.query.scope).toBe("me");
  });
});
