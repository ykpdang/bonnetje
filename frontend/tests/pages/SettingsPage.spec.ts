import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { apiConnection, settled } from "../network";
import { request } from "../../src/api/client";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import SettingsPage from "../../src/pages/SettingsPage.vue";
import type { AhAccount } from "../../src/api/types";

let mounted: VueWrapper | null = null;

async function mountPage() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/settings");
  await router.isReady();
  mounted = mount(SettingsPage, {
    attachTo: document.body,
    global: { plugins: [router, i18n] },
  });
  await settled();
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
const account = (patch: Partial<AhAccount>): AhAccount => ({ ...base, ...patch });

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

const settle = async () => {
  await settled();
  await new Promise((r) => setTimeout(r, 0));
  await settled();
};

describe("SettingsPage", () => {
  it("links to the data quality page and marks the AH account card for links to it", async () => {
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="data-quality-link"]').attributes("href")).toBe("/data");
    expect(wrapper.find("#ah-account").text()).toContain("AH account");
  });

  it("links the pasted text and shows the account as OK with a queued sync", async () => {
    serveAccounts(account({ status: "not_linked" }));
    let posted: unknown = null;
    server.use(
      http.post("/api/ah-account/link", async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json(
          account({ status: "ok", sync: { state: "queued", done: 0, total: null } }),
        );
      }),
    );
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="status"]').text()).toContain("Not linked");

    const text = "login-exit?code=11111111-2222-3333-4444-555555555555";
    await wrapper.find("textarea").setValue(text);
    await wrapper.find('[data-test="link"]').trigger("click");
    await settled();

    expect(posted).toEqual({ text, platform: "ios" });
    expect(wrapper.find('[data-test="status"]').text()).toContain("OK");
    expect(wrapper.find('[data-test="sync-state"]').text()).toContain("Sync queued");
    expect(wrapper.find<HTMLTextAreaElement>("textarea").element.value).toBe("");
  });

  it("explains no_code_found when the text holds no code", async () => {
    serveAccounts(account({ status: "not_linked" }));
    const wrapper = await mountPage();
    await wrapper.find("textarea").setValue("hello");
    await wrapper.find('[data-test="link"]').trigger("click");
    await settled();
    const error = wrapper.find('[data-test="link-error"]');
    expect(error.text()).toContain("ingelogd");
    expect(wrapper.find<HTMLTextAreaElement>("textarea").element.value).toBe("hello");
  });

  it("explains code_exchange_failed when AH rejects the code", async () => {
    serveAccounts(account({ status: "not_linked" }));
    const wrapper = await mountPage();
    await wrapper
      .find("textarea")
      .setValue("login-exit?code=00000000-0000-0000-0000-000000000000");
    await wrapper.find('[data-test="link"]').trigger("click");
    await settled();
    const error = wrapper.find('[data-test="link-error"]').text();
    expect(error).toContain("didn't accept");
    expect(error).toContain("Did you pick the right phone type?");
  });

  it.each([
    [503, "ah_unavailable", "AH is not reachable right now"],
    [413, "payload_too_large", "too large"],
  ])("explains %i %s", async (status, detail, expected) => {
    serveAccounts(account({ status: "not_linked" }));
    server.use(
      http.post("/api/ah-account/link", () => HttpResponse.json({ detail, message: "x" }, { status })),
    );
    const wrapper = await mountPage();
    await wrapper.find("textarea").setValue("login-exit?code=11111111-2222-3333-4444-555555555555");
    await wrapper.find('[data-test="link"]').trigger("click");
    await settled();
    expect(wrapper.find('[data-test="link-error"]').text()).toContain(expected);
  });

  it("tells you to link in Chrome, because Firefox often hides the response", async () => {
    const wrapper = await mountPage();
    const note = wrapper.find('[data-test="browser-note"]').text();
    expect(note).toContain("Chrome");
    expect(note).toContain("Firefox");
  });

  it("opens the AH login in a new tab", async () => {
    const wrapper = await mountPage();
    const a = wrapper.find<HTMLAnchorElement>('[data-test="login-link"]');
    expect(a.attributes("href")).toBe(base.login_urls.ios);
    expect(a.attributes("target")).toBe("_blank");
    expect(a.attributes("rel")).toBe("noopener noreferrer");
  });

  it("defaults to iPhone and switches the login link to Android when picked", async () => {
    serveAccounts(account({ status: "not_linked", platform: null }));
    const wrapper = await mountPage();
    const ios = wrapper.find('[data-test="platform-ios"]');
    const android = wrapper.find('[data-test="platform-android"]');
    expect(ios.attributes("aria-pressed")).toBe("true");
    expect(android.attributes("aria-pressed")).toBe("false");
    expect(wrapper.text()).toContain("Pick the phone you use");

    await android.trigger("click");
    expect(android.attributes("aria-pressed")).toBe("true");
    expect(wrapper.find('[data-test="login-link"]').attributes("href")).toBe(base.login_urls.android);
    expect(wrapper.find('[data-test="relink-as"]').exists()).toBe(false);
  });

  it("sends the picked phone type with the pasted text", async () => {
    serveAccounts(account({ status: "not_linked", platform: null }));
    let posted: unknown = null;
    server.use(
      http.post("/api/ah-account/link", async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json(account({ status: "ok", platform: "android" }));
      }),
    );
    const wrapper = await mountPage();
    await wrapper.find('[data-test="platform-android"]').trigger("click");
    const text = "login-exit?code=11111111-2222-3333-4444-555555555555";
    await wrapper.find("textarea").setValue(text);
    await wrapper.find('[data-test="link"]').trigger("click");
    await settled();
    expect(posted).toEqual({ text, platform: "android" });
    expect(wrapper.find('[data-test="platform"]').text()).toBe("Android");
  });

  it("shows the linked phone type and that switching means linking again", async () => {
    serveAccounts(account({ status: "ok", platform: "android" }));
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="platform"]').text()).toBe("Android");
    expect(wrapper.find('[data-test="switch-platform"]').text()).toContain("link again");
    expect(wrapper.find('[data-test="platform-android"]').attributes("aria-pressed")).toBe("true");
    expect(wrapper.find('[data-test="login-link"]').attributes("href")).toBe(base.login_urls.android);
    expect(wrapper.find('[data-test="relink-as"]').exists()).toBe(false);

    await wrapper.find('[data-test="platform-ios"]').trigger("click");
    expect(wrapper.find('[data-test="relink-as"]').text()).toContain(
      "Linking as iPhone replaces your Android link",
    );
    expect(wrapper.find('[data-test="platform"]').text()).toBe("Android");
  });

  it("does not show a phone type when no account is linked", async () => {
    serveAccounts(account({ status: "not_linked", platform: null }));
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="platform"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="switch-platform"]').exists()).toBe(false);
  });

  it("polls every 2 seconds until the sync is idle, then stops", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const running = account({ status: "ok", sync: { state: "running", done: 3, total: 10 } });
    const idle = account({ status: "ok", sync: { state: "idle", done: 10, total: 10 } });
    const calls = serveAccounts(running, running, idle);
    const wrapper = await mountPage();
    expect(calls.n).toBe(1);
    expect(wrapper.find('[data-test="progress"]').text()).toContain("3");

    await vi.advanceTimersByTimeAsync(2000);
    await settled();
    expect(calls.n).toBe(2);
    await vi.advanceTimersByTimeAsync(2000);
    await settled();
    expect(calls.n).toBe(3);
    expect(wrapper.find('[data-test="progress"]').exists()).toBe(false);

    await vi.advanceTimersByTimeAsync(10000);
    await settled();
    expect(calls.n).toBe(3);
  });

  it("stops polling when unmounted", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const running = account({ status: "ok", sync: { state: "running", done: 0, total: null } });
    const calls = serveAccounts(running);
    const wrapper = await mountPage();
    wrapper.unmount();
    mounted = null;
    await vi.advanceTimersByTimeAsync(10000);
    await settled();
    expect(calls.n).toBe(1);
  });

  it("does not poll while the tab is hidden", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const running = account({ status: "ok", sync: { state: "running", done: 0, total: null } });
    const calls = serveAccounts(running);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await mountPage();
    await vi.advanceTimersByTimeAsync(10000);
    await settled();
    expect(calls.n).toBe(1);

    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await settled();
    expect(calls.n).toBe(2);
  });

  it("starts a sync and shows it as queued", async () => {
    serveAccounts(account({ status: "ok" }));
    const wrapper = await mountPage();
    await wrapper.find('[data-test="sync-now"]').trigger("click");
    await settled();
    expect(wrapper.find('[data-test="sync-state"]').text()).toContain("Sync queued");
  });

  it("shows the last error and warning", async () => {
    serveAccounts(
      account({ status: "needs_relink", last_sync_error: "token expired", last_sync_warning: "no prices" }),
    );
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="status"]').text()).toContain("Needs relinking");
    expect(wrapper.text()).toContain("token expired");
    expect(wrapper.text()).toContain("no prices");
  });

  it("unlinks after confirmation", async () => {
    serveAccounts(account({ status: "ok" }));
    let deleted = false;
    server.use(
      http.delete("/api/ah-account", () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const wrapper = await mountPage();
    await wrapper.find('[data-test="unlink"]').trigger("click");
    await settle();
    expect(deleted).toBe(false);
    document.body.querySelector<HTMLButtonElement>('[data-test="confirm-unlink"]')!.click();
    await settle();
    expect(deleted).toBe(true);
  });

  it("logs out and replaces the page with the returned redirect", async () => {
    const replace = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      replace,
    } as Location);
    server.use(http.post("/auth/logout", () => HttpResponse.json({ redirect: "/bye" })));
    const wrapper = await mountPage();
    await wrapper.find('[data-test="logout"]').trigger("click");
    await settled();
    expect(replace).toHaveBeenCalledWith("/bye");
  });

  it("deletes the data stored for use without a connection on logout", async () => {
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, replace: vi.fn() } as Location);
    server.use(http.post("/auth/logout", () => HttpResponse.json({ redirect: "/bye" })));
    const connection = apiConnection();
    const wrapper = await mountPage();
    connection.down = true;
    await expect(request("GET", "/api/me")).resolves.toBeDefined();
    connection.down = false;
    await wrapper.find('[data-test="logout"]').trigger("click");
    await settled();
    connection.down = true;
    await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
  });
});
