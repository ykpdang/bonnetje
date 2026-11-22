import { afterEach, describe, expect, it } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { http, HttpResponse } from "msw";
import { i18n } from "../../src/i18n";
import { todayAmsterdam } from "../../src/lib/periods";
import { server } from "../../src/mocks/node";
import PeriodPicker from "../../src/components/PeriodPicker.vue";
import { settled } from "../network";

let mounted: VueWrapper | null = null;

async function mountAt(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { render: () => null } }],
  });
  router.push(path);
  await router.isReady();
  mounted = mount(PeriodPicker, { global: { plugins: [router, i18n] }, attachTo: document.body });
  return { router, wrapper: mounted };
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

/** Elements inside the open picker, which renders outside the component. */
const inPopup = (selector: string) => [...document.querySelectorAll<HTMLElement>(`[data-test="period-popup"] ${selector}`)];

async function openPicker(wrapper: VueWrapper) {
  await wrapper.find('[data-test="period-title"]').trigger("click");
  await flushPromises();
}

async function click(el: HTMLElement) {
  el.click();
  await flushPromises();
}

describe("PeriodPicker", () => {
  it("gives the arrows accessible names", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    expect(wrapper.find('button[aria-label="Previous period"]').exists()).toBe(true);
    expect(wrapper.find('button[aria-label="Next period"]').exists()).toBe(true);
  });

  it("has Week, Month, Year and Range buttons and marks the active one", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const kinds = wrapper.findAll("button[aria-pressed]");
    expect(kinds.map((b) => b.text())).toEqual(["Week", "Month", "Year", "Range"]);
    expect(kinds.map((b) => b.attributes("aria-pressed"))).toEqual(["false", "true", "false", "false"]);
  });

  it("steps the period with the arrows", async () => {
    const { wrapper, router } = await mountAt("/?period=month&date=2026-11-21");
    await wrapper.find('button[aria-label="Previous period"]').trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.date).toBe("2026-10-01");
    expect(wrapper.text()).toContain("October 2026");
  });

  it("announces the period label when it changes", async () => {
    const { wrapper } = await mountAt("/?period=month&date=2026-11-21");
    const label = wrapper.find('[aria-live="polite"]');
    expect(label.text()).toBe("November 2026");
  });

  it("jumps to a month from the month grid, across years", async () => {
    const { wrapper, router } = await mountAt("/?period=month&date=2026-11-21");
    await openPicker(wrapper);
    expect(inPopup('[data-test="grid-title"]')[0].textContent).toBe("2026");
    await click(inPopup('[data-test="grid-back"]')[0]);
    expect(inPopup('[data-test="grid-title"]')[0].textContent).toBe("2025");
    const march = inPopup('[data-test="pick-month"]').find((b) => b.textContent?.trim() === "Mar")!;
    await click(march);
    expect(router.currentRoute.value.query).toMatchObject({ period: "month", date: "2025-03-01" });
    expect(wrapper.find('[aria-live="polite"]').text()).toBe("March 2025");
  });

  it("jumps to a week from the calendar", async () => {
    const { wrapper, router } = await mountAt("/?period=week&date=2026-11-21");
    await openPicker(wrapper);
    expect(inPopup('[data-test="grid-title"]')[0].textContent).toBe("November 2026");
    const current = inPopup('[data-test="pick-week"][aria-pressed="true"]');
    expect(current.map((b) => b.getAttribute("aria-label"))).toEqual(["Week 47, 2026"]);
    await click(inPopup('[data-test="grid-forward"]')[0]);
    const week = inPopup('[data-test="pick-week"]').find((b) => b.getAttribute("aria-label") === "Week 50, 2026")!;
    await click(week);
    expect(router.currentRoute.value.query).toMatchObject({ period: "week", date: "2026-12-07" });
  });

  it("jumps to a year", async () => {
    const { wrapper, router } = await mountAt("/?period=year&date=2026-11-21");
    await openPicker(wrapper);
    expect(inPopup('[data-test="grid-title"]')[0].textContent).toBe("2015–2026");
    await click(inPopup('[data-test="pick-year"]').find((b) => b.textContent?.trim() === "2019")!);
    expect(router.currentRoute.value.query).toMatchObject({ period: "year", date: "2019-01-01" });
  });

  it("switches to a range of the shown period and applies a picked range", async () => {
    const { wrapper, router } = await mountAt("/?period=month&date=2026-11-21");
    await wrapper.findAll("button[aria-pressed]")[3].trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toMatchObject({ period: "range", from: "2026-11-01", to: "2026-11-30" });
    expect(router.currentRoute.value.query.date).toBeUndefined();
    const [from] = inPopup('[data-test="range-from"]') as HTMLInputElement[];
    const [to] = inPopup('[data-test="range-to"]') as HTMLInputElement[];
    from.value = "2026-11-03";
    from.dispatchEvent(new Event("input"));
    to.value = "2026-11-09";
    to.dispatchEvent(new Event("input"));
    await click(inPopup('[data-test="range-apply"]')[0]);
    expect(router.currentRoute.value.query).toMatchObject({ period: "range", from: "2026-11-03", to: "2026-11-09" });
    expect(wrapper.find('[aria-live="polite"]').text().replace(/\s/g, " ")).toBe("3–9 Nov 2026");
  });

  it("picks everything from the scope's first receipt up to today with All time", async () => {
    server.use(
      http.get("/api/summary", ({ request }) =>
        new URL(request.url).searchParams.get("scope") === "household:h1"
          ? HttpResponse.json({ first_purchase_at: "2024-03-13T23:30:00Z", receipt_count: 3 })
          : HttpResponse.json({ first_purchase_at: null, receipt_count: 0 }),
      ),
    );
    const { wrapper, router } = await mountAt("/?scope=household:h1&period=range&from=2026-11-03&to=2026-11-09");
    await openPicker(wrapper);
    await click(inPopup('[data-test="range-all"]')[0]);
    await settled();
    // 23:30 UTC is already the next day in Amsterdam.
    expect(router.currentRoute.value.query).toMatchObject({ period: "range", from: "2024-03-14", to: todayAmsterdam() });
    expect(inPopup("*")).toHaveLength(0);
  });

  it("says so when All time cannot find the first receipt", async () => {
    server.use(http.get("/api/summary", () => new HttpResponse(null, { status: 500 })));
    const { wrapper, router } = await mountAt("/?period=range&from=2026-11-03&to=2026-11-09");
    await openPicker(wrapper);
    await click(inPopup('[data-test="range-all"]')[0]);
    await settled();
    expect(inPopup('[role="alert"]')[0].textContent).toContain("Could not");
    expect(router.currentRoute.value.query.from).toBe("2026-11-03");
  });

  it("refuses a range that ends before it starts", async () => {
    const { wrapper, router } = await mountAt("/?period=range&from=2026-11-03&to=2026-11-09");
    await openPicker(wrapper);
    const [from] = inPopup('[data-test="range-from"]') as HTMLInputElement[];
    from.value = "2026-11-20";
    from.dispatchEvent(new Event("input"));
    await click(inPopup('[data-test="range-apply"]')[0]);
    expect(inPopup('[role="alert"]')).toHaveLength(1);
    expect(router.currentRoute.value.query.from).toBe("2026-11-03");
  });

  it("steps a range by its own length", async () => {
    const { wrapper, router } = await mountAt("/?period=range&from=2026-11-03&to=2026-11-09");
    await wrapper.find('button[aria-label="Previous period"]').trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toMatchObject({ from: "2026-10-27", to: "2026-11-02" });
  });
});
