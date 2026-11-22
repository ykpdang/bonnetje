import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { settled } from "../network";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import AppShell from "../../src/components/AppShell.vue";
import PeriodPicker from "../../src/components/PeriodPicker.vue";
import { periodOfToday } from "../../src/composables/useShortcuts";

const mounted: VueWrapper[] = [];
const extra: HTMLElement[] = [];

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  for (const el of extra.splice(0)) el.remove();
});

const stub = { render: () => null };

async function mountPicker(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: stub }] });
  router.push(path);
  await router.isReady();
  const wrapper = mount(PeriodPicker, { global: { plugins: [router, i18n] }, attachTo: document.body });
  mounted.push(wrapper);
  return { router, wrapper };
}

async function mountShell() {
  const stubbed = routes.map((r) => ({ ...r, component: stub }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
  router.push("/");
  await router.isReady();
  const wrapper = mount(AppShell, { global: { plugins: [router, i18n] }, attachTo: document.body });
  mounted.push(wrapper);
  await settled();
  return wrapper;
}

const press = (key: string, init: KeyboardEventInit = {}, target: EventTarget = document.body) =>
  target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init }));

function addToPage<T extends HTMLElement>(el: T): T {
  document.body.append(el);
  extra.push(el);
  return el;
}

const query = (router: ReturnType<typeof createRouter>) => router.currentRoute.value.query;

describe("period shortcuts", () => {
  it("moves to the previous and next period with the arrow keys", async () => {
    const { router } = await mountPicker("/?period=month&date=2026-11-21");
    press("ArrowLeft");
    await flushPromises();
    expect(query(router)).toMatchObject({ period: "month", date: "2026-10-01" });
    press("ArrowRight");
    await flushPromises();
    press("ArrowRight");
    await flushPromises();
    expect(query(router)).toMatchObject({ period: "month", date: "2026-12-01" });
  });

  it("moves by a week, a year, or the length of a range", async () => {
    const week = await mountPicker("/?period=week&date=2026-11-18");
    press("ArrowLeft");
    await flushPromises();
    expect(query(week.router)).toMatchObject({ period: "week", date: "2026-11-09" });
    week.wrapper.unmount();

    const year = await mountPicker("/?period=year&date=2026-03-01");
    press("ArrowRight");
    await flushPromises();
    expect(query(year.router)).toMatchObject({ period: "year", date: "2027-01-01" });
    year.wrapper.unmount();

    const range = await mountPicker("/?period=range&from=2026-11-01&to=2026-11-10");
    press("ArrowLeft");
    await flushPromises();
    expect(query(range.router)).toMatchObject({ period: "range", from: "2026-10-22", to: "2026-10-31" });
  });

  it("keeps the household and the other query keys", async () => {
    const { router } = await mountPicker("/?scope=household:h1&period=month&date=2026-11-21&sort=name");
    press("ArrowLeft");
    await flushPromises();
    expect(query(router)).toMatchObject({ scope: "household:h1", sort: "name" });
  });

  it("jumps to today's period with t", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-22T12:00:00Z"));
    const { router } = await mountPicker("/?period=week&date=2025-03-05");
    press("t");
    await flushPromises();
    expect(query(router)).toMatchObject({ period: "week", date: "2026-11-16" });
  });

  it("makes a range of the same length that ends today", () => {
    const range = { kind: "range" as const, start: "2026-01-01", end: "2026-01-10" };
    expect(periodOfToday(range, "2026-11-22")).toEqual({ kind: "range", start: "2026-11-13", end: "2026-11-22" });
    expect(periodOfToday({ kind: "year", start: "2025-01-01", end: "2025-12-31" }, "2026-11-22")).toEqual({
      kind: "year",
      start: "2026-01-01",
      end: "2026-12-31",
    });
  });

  it("is ignored while typing in a field", async () => {
    const { router } = await mountPicker("/?period=month&date=2026-11-21");
    for (const tag of ["input", "textarea", "select"]) {
      const field = addToPage(document.createElement(tag));
      field.focus();
      press("ArrowLeft", {}, field);
      press("t", {}, field);
    }
    const editable = addToPage(document.createElement("div"));
    editable.contentEditable = "true";
    Object.defineProperty(editable, "isContentEditable", { value: true });
    press("ArrowRight", {}, editable);
    await flushPromises();
    expect(query(router)).toMatchObject({ date: "2026-11-21" });
  });

  it("is ignored while a dialog is open", async () => {
    const { router } = await mountPicker("/?period=month&date=2026-11-21");
    const dialog = addToPage(document.createElement("div"));
    dialog.setAttribute("role", "dialog");
    press("ArrowLeft");
    await flushPromises();
    expect(query(router)).toMatchObject({ date: "2026-11-21" });
    dialog.remove();
    press("ArrowLeft");
    await flushPromises();
    expect(query(router)).toMatchObject({ date: "2026-10-01" });
  });

  it("is ignored while the period picker is open", async () => {
    const { router, wrapper } = await mountPicker("/?period=month&date=2026-11-21");
    await wrapper.get('[data-test="period-title"]').trigger("click");
    await flushPromises();
    press("ArrowLeft");
    await flushPromises();
    expect(query(router)).toMatchObject({ date: "2026-11-21" });
  });

  it("is ignored with a modifier key, which the browser uses itself", async () => {
    const { router } = await mountPicker("/?period=month&date=2026-11-21");
    press("ArrowLeft", { altKey: true });
    press("ArrowLeft", { metaKey: true });
    press("ArrowLeft", { shiftKey: true });
    press("t", { ctrlKey: true });
    await flushPromises();
    expect(query(router)).toMatchObject({ date: "2026-11-21" });
  });

  it("stops listening when the picker goes away", async () => {
    const { router, wrapper } = await mountPicker("/?period=month&date=2026-11-21");
    wrapper.unmount();
    mounted.length = 0;
    press("ArrowLeft");
    await flushPromises();
    expect(query(router).date).toBeUndefined();
  });
});

describe("keyboard shortcuts help", () => {
  const help = () => document.querySelector('[data-test="shortcuts-list"]');

  it("opens with ? and lists the shortcuts", async () => {
    await mountShell();
    press("?", { shiftKey: true });
    await settled();
    const text = help()!.textContent!;
    expect(text).toContain("Search");
    expect(text).toContain("Previous week, month, year or range");
    expect(text).toContain("Next week, month, year or range");
    expect(text).toContain("Go to today's period");
    expect(text).toContain("Show this list");
    expect(document.querySelector('[role="dialog"]')!.getAttribute("aria-labelledby")).toBeTruthy();
  });

  it("closes with Escape", async () => {
    await mountShell();
    press("?", { shiftKey: true });
    await settled();
    press("Escape", {}, document.querySelector('[role="dialog"]')!);
    await settled();
    expect(help()).toBeNull();
  });

  it("is ignored while typing in a field", async () => {
    await mountShell();
    const field = addToPage(document.createElement("input"));
    field.focus();
    press("?", { shiftKey: true }, field);
    await settled();
    expect(help()).toBeNull();
  });

  it("is ignored while another dialog is open", async () => {
    await mountShell();
    addToPage(document.createElement("div")).setAttribute("role", "dialog");
    press("?", { shiftKey: true });
    await settled();
    expect(help()).toBeNull();
  });
});
