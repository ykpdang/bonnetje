import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, USER_A } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import AppShell from "../../src/components/AppShell.vue";
import type { AhAccount } from "../../src/api/types";

const base = fixtures.ahAccounts[USER_A];
const account = (patch: Partial<AhAccount>): AhAccount => ({ ...base, ...patch });
const SYNCED_AT = "2026-11-21T08:00:00Z";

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

const mounted: VueWrapper[] = [];

async function mountAt(path = "/") {
  // The shell only needs the paths; loading the real pages is slow and not under test.
  const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
  router.push(path);
  await router.isReady();
  const wrapper = mount(AppShell, { global: { plugins: [router, i18n] } });
  mounted.push(wrapper);
  await settled();
  return wrapper;
}

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
});

const find = (w: VueWrapper, test: string) => w.find(`[data-test="${test}"]`);

describe("sync status in the header", () => {
  it("shows when it last synced and Sync now while all is well", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-21T10:05:00Z"));
    serveAccounts(account({ last_sync_at: SYNCED_AT }));
    const wrapper = await mountAt();
    expect(find(wrapper, "sync-text").text()).toBe("Synced 2h ago");
    expect(find(wrapper, "sync-dot").attributes("aria-hidden")).toBe("true");
    const button = find(wrapper, "sync-now");
    expect(button.text()).toBe("Sync now");
    expect(button.attributes("disabled")).toBeUndefined();
    expect(find(wrapper, "shell-relink").exists()).toBe(false);
    expect(find(wrapper, "shell-failed").exists()).toBe(false);
  });

  it("says when it has never synced", async () => {
    serveAccounts(account({ last_sync_at: null }));
    const wrapper = await mountAt();
    expect(find(wrapper, "sync-text").text()).toBe("Not synced yet");
    expect(find(wrapper, "sync-now").attributes("disabled")).toBeUndefined();
  });

  it("shows the progress on a disabled button while a sync runs, without the old failure", async () => {
    serveAccounts(
      account({ last_sync_error: "AH is down", sync: { state: "running", done: 3, total: 12 } }),
    );
    const wrapper = await mountAt();
    const button = find(wrapper, "sync-now");
    expect(button.text()).toBe("Syncing 3/12");
    expect(button.attributes("disabled")).toBeDefined();
    expect(find(wrapper, "shell-failed").exists()).toBe(false);
  });

  it("disables the button while a sync is queued", async () => {
    serveAccounts(account({ sync: { state: "queued", done: 0, total: null } }));
    const wrapper = await mountAt();
    expect(find(wrapper, "sync-now").text()).toBe("Queued…");
    expect(find(wrapper, "sync-now").attributes("disabled")).toBeDefined();
  });

  it("warns that the AH login expired and links to the AH account settings", async () => {
    serveAccounts(account({ status: "needs_relink", last_sync_error: "AH login expired" }));
    const wrapper = await mountAt("/receipts");
    const banner = find(wrapper, "shell-relink");
    expect(banner.text()).toContain("Your AH login has expired");
    expect(banner.find("a").attributes("href")).toBe("/settings#ah-account");
    expect(find(wrapper, "sync-now").exists()).toBe(false);
    expect(find(wrapper, "shell-failed").exists()).toBe(false);
  });

  it("explains a failed sync and links to the data quality page", async () => {
    serveAccounts(account({ last_sync_error: "Could not renew the AH login because AH did not answer." }));
    const wrapper = await mountAt("/products");
    const banner = find(wrapper, "shell-failed");
    expect(banner.text()).toContain("The last sync failed: Could not renew the AH login because AH did not answer.");
    expect(banner.find("a").attributes("href")).toBe("/data");
    expect(find(wrapper, "sync-now").attributes("disabled")).toBeUndefined();
  });

  it("leaves the warning to the AH account card on Settings", async () => {
    serveAccounts(account({ status: "needs_relink" }));
    const wrapper = await mountAt("/settings");
    expect(find(wrapper, "shell-relink").exists()).toBe(false);
  });

  it("links to Settings when no AH account is linked", async () => {
    serveAccounts(account({ status: "not_linked", platform: null, last_sync_at: null }));
    const wrapper = await mountAt();
    expect(find(wrapper, "sync-text").text()).toBe("AH not linked");
    expect(find(wrapper, "sync-text").attributes("href")).toBe("/settings#ah-account");
    expect(find(wrapper, "sync-now").exists()).toBe(false);
  });

  it("starts a sync with Sync now and shows it as queued", async () => {
    serveAccounts(account({}));
    let posts = 0;
    server.use(
      http.post("/api/sync", () => {
        posts += 1;
        return HttpResponse.json(account({ sync: { state: "queued", done: 0, total: null } }), { status: 202 });
      }),
    );
    const wrapper = await mountAt();
    await find(wrapper, "sync-now").trigger("click");
    await settled();
    expect(posts).toBe(1);
    expect(find(wrapper, "sync-now").text()).toBe("Queued…");
    expect(find(wrapper, "sync-now").attributes("disabled")).toBeDefined();
    expect(find(wrapper, "sync-start-error").exists()).toBe(false);
  });

  it("follows the progress of a started sync until it is done", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const calls = serveAccounts(
      account({}),
      account({ sync: { state: "running", done: 2, total: 5 } }),
      account({ last_sync_at: "2026-11-22T09:00:00Z" }),
    );
    server.use(
      http.post("/api/sync", () =>
        HttpResponse.json(account({ sync: { state: "queued", done: 0, total: null } }), { status: 202 }),
      ),
    );
    const wrapper = await mountAt();
    await find(wrapper, "sync-now").trigger("click");
    await settled();

    await vi.advanceTimersByTimeAsync(10_000);
    await settled();
    expect(find(wrapper, "sync-now").text()).toBe("Syncing 2/5");

    await vi.advanceTimersByTimeAsync(10_000);
    await settled();
    expect(find(wrapper, "sync-now").text()).toBe("Sync now");
    expect(calls.n).toBe(3);
  });

  it("does not poll while no sync runs", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const calls = serveAccounts(account({}));
    await mountAt();
    await vi.advanceTimersByTimeAsync(60_000);
    await settled();
    expect(calls.n).toBe(1);
  });

  it("says when a sync could not be started and reloads an account that changed", async () => {
    const calls = serveAccounts(account({}), account({ status: "needs_relink" }));
    server.use(
      http.post("/api/sync", () =>
        HttpResponse.json({ detail: "not_linked", message: "Link your AH account again" }, { status: 409 }),
      ),
    );
    const wrapper = await mountAt();
    await find(wrapper, "sync-now").trigger("click");
    await settled();
    expect(find(wrapper, "sync-start-error").text()).toContain("Could not start a sync");
    expect(calls.n).toBe(2);
    expect(find(wrapper, "shell-relink").exists()).toBe(true);
  });
});
