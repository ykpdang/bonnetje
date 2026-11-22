import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { useScope } from "../../src/composables/useScope";
import { todayAmsterdam } from "../../src/lib/periods";

async function setup(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { render: () => null } }],
  });
  router.push(path);
  await router.isReady();
  let api!: ReturnType<typeof useScope>;
  const Host = defineComponent({
    setup() {
      api = useScope();
      return () => h("div");
    },
  });
  mount(Host, { global: { plugins: [router] } });
  return { router, api };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useScope", () => {
  it("uses defaults when the query is empty", async () => {
    const { api } = await setup("/");
    expect(api.scope.value).toBe("me");
    expect(api.kind.value).toBe("month");
    expect(api.date.value).toBe(todayAmsterdam());
  });

  it("reads state from the query", async () => {
    const { api } = await setup("/?scope=h1&period=week&date=2026-11-02");
    expect(api.scope.value).toBe("h1");
    expect(api.kind.value).toBe("week");
    expect(api.date.value).toBe("2026-11-02");
    expect(api.period.value.start).toBe("2026-11-02");
  });

  it("writes changes back to the query", async () => {
    const { api, router } = await setup("/?scope=me&period=month&date=2026-11-21");
    await api.setScope("h1");
    expect(router.currentRoute.value.query.scope).toBe("h1");
    await api.setKind("year");
    expect(router.currentRoute.value.query.period).toBe("year");
    expect(router.currentRoute.value.query.date).toBe("2026-11-21");
    expect(api.kind.value).toBe("year");
  });

  it("steps back one month", async () => {
    const { api, router } = await setup("/?period=month&date=2026-11-21");
    await api.step(-1);
    expect(api.date.value).toBe("2026-10-01");
    expect(router.currentRoute.value.query.date).toBe("2026-10-01");
  });

  it("follows today when the day changes", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    vi.setSystemTime(new Date("2026-11-21T12:00:00Z"));
    const { api } = await setup("/");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(api.date.value).toBe("2026-11-21");
    vi.setSystemTime(new Date("2026-11-22T12:00:00Z"));
    document.dispatchEvent(new Event("visibilitychange"));
    expect(api.date.value).toBe("2026-11-22");
    expect(api.period.value.start).toBe("2026-11-01");
  });

  it("ignores an invalid period kind", async () => {
    const { api } = await setup("/?period=decade");
    expect(api.kind.value).toBe("month");
  });

  it("reads a range from the query", async () => {
    const { api } = await setup("/?period=range&from=2026-11-03&to=2026-11-09");
    expect(api.kind.value).toBe("range");
    expect(api.period.value).toEqual({ kind: "range", start: "2026-11-03", end: "2026-11-09" });
    expect(api.periodKey.value).toBe("range:2026-11-03:2026-11-09");
  });

  it("falls back to a month for a broken range", async () => {
    for (const query of ["from=2026-11-09&to=2026-11-03", "from=2026-11-03", "from=2026-13-01&to=2026-13-02"]) {
      const { api } = await setup(`/?period=range&date=2026-11-21&${query}`);
      expect(api.kind.value).toBe("month");
      expect(api.period.value.start).toBe("2026-11-01");
    }
  });

  it("leaves a range for a month at its first day and keeps other query keys", async () => {
    const { api, router } = await setup("/?period=range&from=2026-10-03&to=2026-11-09&q=melk");
    await api.setKind("month");
    expect(router.currentRoute.value.query).toEqual({ scope: "me", period: "month", date: "2026-10-03", q: "melk" });
  });

  it("jumps to a given period", async () => {
    const { api, router } = await setup("/?period=month&date=2026-11-21");
    await api.jump({ kind: "range", start: "2026-01-01", end: "2026-01-31" });
    expect(router.currentRoute.value.query).toEqual({
      scope: "me",
      period: "range",
      from: "2026-01-01",
      to: "2026-01-31",
    });
  });
});
