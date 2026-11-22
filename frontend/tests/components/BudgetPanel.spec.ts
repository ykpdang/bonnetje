import { afterEach, describe, expect, it } from "vitest";
import { DOMWrapper, mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { HOUSEHOLD_ID } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import { periodFor } from "../../src/lib/periods";
import type { BudgetsUpdate } from "../../src/api/types";
import BudgetPanel from "../../src/components/BudgetPanel.vue";

const NOVEMBER = periodFor("month", "2026-11-21");
const HOUSEHOLD = `household:${HOUSEHOLD_ID}`;

let mounted: VueWrapper | null = null;

async function mountPanel(scope = "me", month = NOVEMBER) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/");
  await router.isReady();
  mounted = mount(BudgetPanel, { props: { scope, month }, attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

/** Wait for the dialog, which renders in a portal after a tick. */
async function settle() {
  await settled();
  await new Promise((r) => setTimeout(r, 0));
  await settled();
}

const inBody = (selector: string) => new DOMWrapper(document.body.querySelector<HTMLElement>(selector)!);
const allInBody = (selector: string) => [...document.body.querySelectorAll<HTMLElement>(selector)].map((e) => new DOMWrapper(e));

describe("BudgetPanel", () => {
  it("shows the month's pace against the budget and per category", async () => {
    const wrapper = await mountPanel();
    expect(wrapper.find("h2").text()).toBe("Budget for November");
    // € 27,40 spent by 21 of 30 days, at an even pace.
    expect(wrapper.find('[data-test="budget-headline"]').text()).toBe(
      "At this pace about € 39 by 30 Nov (budget € 40).",
    );
    expect(wrapper.text()).toContain("not enough history yet");
    const rows = wrapper.findAll('[data-test="budget-row"]').map((r) => r.text());
    expect(rows[0]).toContain("Total");
    expect(rows[0]).toContain("€ 27,40 of € 40");
    expect(rows[1]).toContain("Zuivel");
    expect(rows[1]).toContain("€ 13,56 of € 15");
    expect(rows[1]).toContain("about € 19 by the end of the month");
  });

  it("sets a budget from the dialog", async () => {
    let sent: BudgetsUpdate | null = null;
    server.use(
      http.put("/api/budgets", async ({ request }) => {
        sent = (await request.clone().json()) as BudgetsUpdate;
        return undefined;
      }),
    );
    const wrapper = await mountPanel();
    await wrapper.find('[data-test="budget-edit"]').trigger("click");
    await settle();
    await inBody('[data-test="budget-total"]').setValue("450,50");
    inBody('[data-test="budget-add"]').element.click();
    await settle();
    const [, added] = allInBody('[data-test="budget-form-row"]');
    await added.find("select").setValue("ah:1301");
    await added.find("input").setValue("20");
    inBody('[data-test="budget-save"]').element.click();
    await settle();
    expect(sent).toEqual({
      total_cents: 45050,
      categories: [
        { key: "group:dairy", amount_cents: 1500 },
        { key: "ah:1301", amount_cents: 2000 },
      ],
    });
    expect(wrapper.find('[data-test="budget-headline"]').text()).toContain("(budget € 450,50)");
    expect(wrapper.findAll('[data-test="budget-row"]').map((r) => r.text()).join(" ")).toContain("Brood, gebak");
  });

  it("refuses an amount that is not in euros", async () => {
    const wrapper = await mountPanel();
    await wrapper.find('[data-test="budget-edit"]').trigger("click");
    await settle();
    await inBody('[data-test="budget-total"]').setValue("lots");
    inBody('[data-test="budget-save"]').element.click();
    await settle();
    expect(document.body.querySelector('[role="alert"]')?.textContent).toContain("Enter amounts in euros");
  });

  it("flags a budget whose category no longer exists and leaves it out of the save", async () => {
    server.use(
      http.get("/api/budgets", () =>
        HttpResponse.json({
          can_edit: true,
          total_cents: null,
          categories: [{ key: "group:00000000-0000-4000-8000-000000000000", name: null, amount_cents: 1000 }],
        }),
      ),
    );
    let sent: BudgetsUpdate | null = null;
    server.use(
      http.put("/api/budgets", async ({ request }) => {
        sent = (await request.clone().json()) as BudgetsUpdate;
        return HttpResponse.json({ can_edit: true, total_cents: null, categories: [] });
      }),
    );
    const wrapper = await mountPanel();
    await wrapper.find('[data-test="budget-edit"]').trigger("click");
    await settle();
    expect(inBody('[data-test="budget-gone"]').text()).toContain("Category no longer exists");
    expect(document.body.querySelector('[data-test="budget-form-row"] select')).toBeNull();
    inBody('[data-test="budget-save"]').element.click();
    await settle();
    expect(sent).toEqual({ total_cents: null, categories: [] });
  });

  it("removes a gone category with its remove button", async () => {
    server.use(
      http.get("/api/budgets", () =>
        HttpResponse.json({
          can_edit: true,
          total_cents: null,
          categories: [{ key: "ah:999999", name: null, amount_cents: 1000 }],
        }),
      ),
    );
    const wrapper = await mountPanel();
    await wrapper.find('[data-test="budget-edit"]').trigger("click");
    await settle();
    inBody('[data-test="budget-remove"]').element.click();
    await settle();
    expect(document.body.querySelector('[data-test="budget-gone"]')).toBeNull();
  });

  it("points at the rows the API refused", async () => {
    server.use(
      http.put("/api/budgets", () =>
        HttpResponse.json(
          { detail: "invalid_request", message: "refused", keys: ["ah:2"] },
          { status: 422 },
        ),
      ),
    );
    const wrapper = await mountPanel();
    await wrapper.find('[data-test="budget-edit"]').trigger("click");
    await settle();
    inBody('[data-test="budget-save"]').element.click();
    await settle();
    expect(document.body.querySelector('[role="alert"]')?.textContent).toContain("Fix or remove the rows");
    expect(document.body.textContent).not.toContain("Could not save the budget");
  });

  it("lets a household member read but not change the budget", async () => {
    server.use(
      http.get("/api/budgets", () =>
        HttpResponse.json({ can_edit: false, total_cents: 5000, categories: [] }),
      ),
    );
    const wrapper = await mountPanel(HOUSEHOLD);
    expect(wrapper.find('[data-test="budget-edit"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("Only household owners can change this budget.");
    expect(wrapper.find('[data-test="budget-headline"]').text()).toContain("(budget € 50)");
  });

  it("offers to set a budget when there is none", async () => {
    server.use(http.get("/api/budgets", () => HttpResponse.json({ can_edit: true, total_cents: null, categories: [] })));
    server.use(
      http.get("/api/budgets/pace", () =>
        HttpResponse.json({
          month_start: "2026-11-01",
          month_end: "2026-11-30",
          as_of: "2026-11-21",
          spent_cents: 2740,
          projected_cents: 3700,
          method: "curve",
          share: 0.74,
          budget_cents: null,
          categories: [],
        }),
      ),
    );
    const wrapper = await mountPanel();
    expect(wrapper.find('[data-test="budget-edit"]').text()).toBe("Set budget");
    expect(wrapper.find('[data-test="budget-headline"]').text()).toMatch(/€ 37\b.*30 Nov/);
    expect(wrapper.text()).toContain("No budget set for this month.");
  });
});
