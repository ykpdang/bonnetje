import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { defineComponent, h } from "vue";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { useAsync } from "../../src/composables/useAsync";
import { adopt, dataVersion, useSyncWatch } from "../../src/composables/useSyncWatch";
import type { AhAccount } from "../../src/api/types";

let mounted: VueWrapper | null = null;
let loads = 0;
let loadingSeen = false;

/** Mounts the app-wide watch plus a page-like consumer that refetches live. */
function mountHost(live: boolean | "finished" = true) {
  loads = 0;
  loadingSeen = false;
  const Host = defineComponent({
    setup() {
      useSyncWatch();
      const data = useAsync(async () => ++loads, [], live);
      return () => {
        if (data.loading.value) loadingSeen = true;
        return h("p", { "data-test": "value" }, String(data.data.value));
      };
    },
  });
  mounted = mount(Host, { attachTo: document.body });
  return mounted;
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const base = fixtures.ahAccounts[Object.keys(fixtures.ahAccounts)[1]];
const account = (patch: Partial<AhAccount>): AhAccount => ({ ...base, status: "ok", ...patch });
const running = (done: number) =>
  account({ sync: { state: "running", done, total: 100 } });
const idle = account({ sync: { state: "idle", done: 0, total: null } });

/** Serve the given accounts in order from GET /api/ah-account, repeating the last. */
function serveAccounts(...accounts: AhAccount[]) {
  const calls = { n: 0 };
  server.use(
    http.get("/api/ah-account", () => {
      const a = accounts[Math.min(calls.n, accounts.length - 1)];
      calls.n += 1;
      return HttpResponse.json(a);
    }),
  );
  return calls;
}

const fakeTimers = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
const tick = async (ms: number) => {
  await vi.advanceTimersByTimeAsync(ms);
  await flushPromises();
};

describe("useSyncWatch", () => {
  it("checks once and never polls when no sync runs", async () => {
    fakeTimers();
    const calls = serveAccounts(idle);
    mountHost();
    await flushPromises();
    await tick(60_000);
    expect(calls.n).toBe(1);
  });

  it("polls every 10 seconds while a sync runs and stops when it is idle", async () => {
    fakeTimers();
    const calls = serveAccounts(running(1), running(1), idle);
    mountHost();
    await flushPromises();
    expect(calls.n).toBe(1);
    await tick(9_000);
    expect(calls.n).toBe(1);
    await tick(1_000);
    expect(calls.n).toBe(2);
    await tick(10_000);
    expect(calls.n).toBe(3);
    await tick(60_000);
    expect(calls.n).toBe(3);
  });

  it("refetches page data when the sync made progress, without a loading state", async () => {
    fakeTimers();
    serveAccounts(running(10), running(10), running(25), idle);
    const wrapper = mountHost();
    await flushPromises();
    expect(loads).toBe(1);
    loadingSeen = false; // the first load may show loading
    const version = dataVersion.value;

    await tick(10_000); // no new receipts yet
    expect(loads).toBe(1);

    await tick(10_000); // done 10 -> 25
    expect(loads).toBe(2);
    expect(dataVersion.value).toBe(version + 1);
    expect(wrapper.get('[data-test="value"]').text()).toBe("2");

    await tick(10_000); // finished
    expect(loads).toBe(3);
    expect(dataVersion.value).toBe(version + 2);
    expect(loadingSeen).toBe(false);
  });

  it("refetches with live set to finished only when the sync is done", async () => {
    fakeTimers();
    serveAccounts(running(10), running(10), running(25), running(60), idle);
    mountHost("finished");
    await flushPromises();
    expect(loads).toBe(1);
    await tick(10_000);
    await tick(10_000); // progress
    await tick(10_000); // progress
    expect(loads).toBe(1);
    await tick(10_000); // finished
    expect(loads).toBe(2);
  });

  it("keeps the old data when a silent refetch fails", async () => {
    fakeTimers();
    serveAccounts(running(1), running(5));
    mounted = mount(
      defineComponent({
        setup() {
          useSyncWatch();
          let calls = 0;
          const data = useAsync(
            async () => {
              calls += 1;
              if (calls > 1) throw new Error("down");
              return "first";
            },
            [],
            true,
          );
          return () => h("p", { "data-test": "value" }, `${data.data.value}/${data.error.value}`);
        },
      }),
    );
    await flushPromises();
    await tick(10_000);
    expect(mounted.get('[data-test="value"]').text()).toBe("first/null");
  });

  it("does not poll while the tab is hidden and resumes when visible", async () => {
    fakeTimers();
    const calls = serveAccounts(running(1));
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    mountHost();
    await flushPromises();
    await tick(60_000);
    expect(calls.n).toBe(1);

    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    expect(calls.n).toBe(2);
    await tick(10_000);
    expect(calls.n).toBe(3);
  });

  it("stops polling when unmounted", async () => {
    fakeTimers();
    const calls = serveAccounts(running(1));
    const wrapper = mountHost();
    await flushPromises();
    wrapper.unmount();
    mounted = null;
    await tick(60_000);
    expect(calls.n).toBe(1);
  });

  it("notices a sync that started while idle when the tab becomes visible", async () => {
    fakeTimers();
    const calls = serveAccounts(idle, running(1), running(1));
    mountHost();
    await flushPromises();
    await tick(60_000);
    expect(calls.n).toBe(1);

    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    expect(calls.n).toBe(2);
    await tick(10_000);
    expect(calls.n).toBe(3);
  });

  it("ignores a fetch that was in flight when a newer state was adopted", async () => {
    fakeTimers();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let n = 0;
    server.use(
      http.get("/api/ah-account", async () => {
        n += 1;
        if (n === 2) await gate;
        return HttpResponse.json(idle);
      }),
    );
    mountHost();
    await flushPromises();
    document.dispatchEvent(new Event("visibilitychange")); // slow fetch starts
    await flushPromises();
    expect(n).toBe(2);

    adopt(running(0)); // the user started a sync
    release();
    await flushPromises();

    await tick(10_000); // polling still runs, so the stale idle did not win
    expect(n).toBe(3);
  });

  it("retries a failed first check", async () => {
    fakeTimers();
    let n = 0;
    server.use(
      http.get("/api/ah-account", () => {
        n += 1;
        return n === 1 ? HttpResponse.json({}, { status: 500 }) : HttpResponse.json(idle);
      }),
    );
    mountHost();
    await flushPromises();
    expect(n).toBe(1);
    await tick(10_000);
    expect(n).toBe(2);
    await tick(60_000);
    expect(n).toBe(2);
  });
});
