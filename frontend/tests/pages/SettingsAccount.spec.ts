import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { apiConnection, settled } from "../network";
import { request } from "../../src/api/client";
import { server } from "../../src/mocks/node";
import { fixtures, USER_A, USER_B } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { accountsOf, MOCK_PASSWORD } from "../../src/mocks/accounts";
import type { MockDb } from "../../src/mocks/db";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import SettingsPage from "../../src/pages/SettingsPage.vue";

let mounted: VueWrapper | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

function serve(change: (db: MockDb) => void = () => {}): MockDb {
  const db = makeDb(fixtures);
  change(db);
  server.use(...handlers(db));
  return db;
}

async function mountPage() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/settings");
  await router.isReady();
  mounted = mount(SettingsPage, { attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

const find = (selector: string) => document.body.querySelector<HTMLElement>(selector);

/** Type into an input that may live in a dialog outside the wrapper. */
function type(selector: string, value: string) {
  const input = find(selector) as HTMLInputElement;
  input.value = value;
  input.dispatchEvent(new Event("input"));
}

describe("password", () => {
  async function change(wrapper: VueWrapper, current: string, next: string, repeat = next) {
    await wrapper.find('input[name="current-password"]').setValue(current);
    await wrapper.find('[data-test="password-form"] input[name="new-password"]').setValue(next);
    await wrapper.find('input[name="repeat-password"]').setValue(repeat);
    await wrapper.find('[data-test="password-form"]').trigger("submit");
    await settled();
  }

  it("changes the password", async () => {
    const db = serve();
    const wrapper = await mountPage();
    await change(wrapper, MOCK_PASSWORD, "another long password");
    expect(wrapper.find('[data-test="password-saved"]').text()).toContain("other devices are logged out");
    expect(accountsOf(db).byUser[USER_A].password).toBe("another long password");
    expect(wrapper.find<HTMLInputElement>('input[name="current-password"]').element.value).toBe("");
  });

  it.each([
    ["wrong current password", "nope", "another long password", "Your current password is wrong."],
    ["short", MOCK_PASSWORD, "short", "Your password is too short. Use at least 12 characters."],
    ["name", MOCK_PASSWORD, "anna@example.com", "Your password can't be your username, email or name."],
  ])("explains a %s", async (_case, current, next, message) => {
    serve();
    const wrapper = await mountPage();
    await change(wrapper, current, next);
    expect(wrapper.find('[data-test="password-error"]').text()).toBe(message);
  });

  it("says how long to wait after too many wrong passwords", async () => {
    serve((db) => {
      accountsOf(db).failures = 99;
    });
    const wrapper = await mountPage();
    await change(wrapper, "nope", "another long password");
    expect(wrapper.find('[data-test="password-error"]').text()).toContain("Try again in 5 minutes");
  });

  it("is not offered to someone who logs in without a password", async () => {
    serve((db) => {
      db.viewer = USER_B;
    });
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="password-form"]').exists()).toBe(false);
  });
});

describe("notifications", () => {
  async function add(wrapper: VueWrapper, url: string) {
    await wrapper.find('input[name="notification-url"]').setValue(url);
    await wrapper.find('[data-test="target-form"]').trigger("submit");
    await settled();
  }

  it("explains Apprise URLs with examples", async () => {
    serve();
    const wrapper = await mountPage();
    const help = wrapper.find('[data-test="apprise-help"]');
    expect(help.text()).toContain("ntfy://my-topic");
    expect(help.find("a").attributes("rel")).toBe("noopener noreferrer");
    expect(wrapper.find('[data-test="no-targets"]').exists()).toBe(true);
  });

  it("adds a URL and shows it by its kind only", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://my-secret-topic");
    const target = wrapper.find('[data-test="target"]');
    expect(target.text()).toContain("ntfy");
    expect(target.text()).not.toContain("my-secret-topic");
    expect(target.find('[data-test="target-status"]').text()).toBe("Not tested yet");
    expect(wrapper.find<HTMLInputElement>('input[name="notification-url"]').element.value).toBe("");
  });

  it("names services by what people know them as", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "tgram://bot-token/chat-id");
    await add(wrapper, "mailtos://user:secret@example.com");
    const names = wrapper.findAll('[data-test="target"]').map((x) => x.text());
    expect(names[0]).toContain("Telegram");
    expect(names[1]).toContain("Email");
  });

  it.each([
    ["not a url", "That URL is not one Apprise understands"],
    ["ftp://files.example.com", "not allowed on this server"],
    ["ntfys://192.168.1.2/topic", "private or local address"],
    ["ntfys://nowhere.invalid/topic", "could not be found"],
  ])("explains why %j is refused", async (url, message) => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, url);
    expect(wrapper.find('[data-test="target-error"]').text()).toContain(message);
    expect(wrapper.find('[data-test="target"]').exists()).toBe(false);
  });

  it("explains the limit on URLs", async () => {
    serve((db) => {
      accountsOf(db).maxTargets = 1;
      db.viewer = USER_B;
    });
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://one");
    await add(wrapper, "ntfy://two");
    expect(wrapper.find('[data-test="target-error"]').text()).toContain("Remove one first");
    expect(wrapper.findAll('[data-test="target"]')).toHaveLength(1);
  });

  it("sends a test and polls until it is sent", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await wrapper.find('[data-test="target-test"]').trigger("click");
    await settled();
    const pending = wrapper.find('[data-test="target-status"]').text();
    expect(pending).not.toBe("");
    expect(wrapper.find('[data-test="target-test"]').attributes("disabled")).toBeDefined();

    await vi.advanceTimersByTimeAsync(3000);
    await settled();
    expect(wrapper.find('[data-test="target-status"]').text()).toBe(pending);
    await vi.advanceTimersByTimeAsync(3000);
    await settled();
    expect(wrapper.find('[data-test="target-status"]').text()).toContain("Test message sent");
  });

  it("stops waiting for a test message after a minute", async () => {
    serve();
    let fetches = 0;
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    server.use(
      http.get("/api/notifications", () => {
        fetches += 1;
        return HttpResponse.json({
          enabled: true,
          max_targets: 0,
          settings: { notify_relink: true, notify_sync_failing: true, weekly_enabled: false, monthly_enabled: false, weekly_weekday: 0, summary_hour: 8 },
          targets: [{ id: "t", kind: "ntfy", created_at: "2026-11-01T10:00:00Z", test_pending: true, tested_at: null, test_ok: null }],
        });
      }),
    );
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await wrapper.find('[data-test="target-test"]').trigger("click");
    await settled();
    for (let i = 0; i < 25; i++) {
      await vi.advanceTimersByTimeAsync(3000);
      await settled();
    }
    expect(fetches).toBe(20);
    expect(wrapper.find('[data-test="target-status"]').text()).toContain("No answer yet");
    expect(wrapper.find('[data-test="target-test"]').attributes("disabled")).toBeUndefined();
  });

  it("stops polling when the page goes away", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await wrapper.find('[data-test="target-test"]').trigger("click");
    await settled();
    let fetches = 0;
    server.use(http.get("/api/notifications", () => { fetches += 1; return HttpResponse.json({}); }));
    wrapper.unmount();
    mounted = null;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetches).toBe(0);
  });

  it("locks the settings while they are saved", async () => {
    serve();
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const wrapper = await mountPage();
    server.use(
      http.put("/api/notifications/settings", async () => {
        await gate;
        return undefined;
      }),
    );
    await wrapper.find('[data-test="notify-weekly"]').setValue(true);
    await wrapper.find('[data-test="notify-settings"]').trigger("submit");
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-test="notify-fields"]').attributes("disabled")).toBeDefined();
    release();
    await settled();
    expect(wrapper.find('[data-test="notify-fields"]').attributes("disabled")).toBeUndefined();
  });

  it("shows a failed test", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://fail-topic");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await wrapper.find('[data-test="target-test"]').trigger("click");
    await settled();
    await vi.advanceTimersByTimeAsync(6000);
    await settled();
    const status = wrapper.find('[data-test="target-status"]');
    expect(status.text()).toContain("The test message failed");
    expect(status.attributes("role")).toBe("status");
    expect(wrapper.find('[data-test="target-test"]').attributes("disabled")).toBeUndefined();
  });

  it("explains that tests need notifications turned on", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    server.use(
      http.post("/api/notifications/targets/:id/test", () =>
        HttpResponse.json({ detail: "notifications_disabled", message: "x" }, { status: 409 }),
      ),
    );
    await wrapper.find('[data-test="target-test"]').trigger("click");
    await settled();
    expect(wrapper.find('[data-test="target-error"]').text()).toMatch(/Notifications.*turned off/);
  });

  it("says when the server sends no notifications and disables tests", async () => {
    serve((db) => {
      accountsOf(db).notificationsEnabled = false;
    });
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    expect(wrapper.find('[data-test="notifications-off"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="target-test"]').attributes("disabled")).toBeDefined();
  });

  it("removes a URL", async () => {
    serve();
    const wrapper = await mountPage();
    await add(wrapper, "ntfy://topic");
    await wrapper.find('[data-test="target-remove"]').trigger("click");
    await settled();
    expect(wrapper.find('[data-test="target"]').exists()).toBe(false);
  });

  it("saves the whole settings object", async () => {
    serve();
    let sent: unknown = null;
    const wrapper = await mountPage();
    server.use(
      http.put("/api/notifications/settings", async ({ request }) => {
        sent = await request.clone().json();
        return undefined;
      }),
    );
    expect(wrapper.find('[data-test="notify-save"]').attributes("disabled")).toBeDefined();
    expect(wrapper.find('[data-test="notify-weekday"]').attributes("disabled")).toBeDefined();
    await wrapper.find('[data-test="notify-weekly"]').setValue(true);
    await wrapper.find('[data-test="notify-weekday"]').setValue("4");
    await wrapper.find('[data-test="notify-hour"]').setValue("18");
    await wrapper.find('[data-test="notify-settings"]').trigger("submit");
    await settled();
    expect(sent).toEqual({
      notify_relink: true,
      notify_sync_failing: true,
      weekly_enabled: true,
      monthly_enabled: true,
      weekly_weekday: 4,
      summary_hour: 18,
    });
    expect(wrapper.find('[data-test="notify-saved"]').text()).toBe("Saved");
  });
});

describe("your data", () => {
  it("downloads the export as a file", async () => {
    serve();
    const wrapper = await mountPage();
    const link = wrapper.find('[data-test="export-account"]');
    expect(link.attributes("href")).toBe("/api/account/export");
    expect(link.attributes("download")).toBeDefined();
    const res = await fetch("/api/account/export");
    expect(res.headers.get("Content-Type")).toBe("application/zip");
  });

  it("has no data download in the demo, which cannot download it", async () => {
    vi.stubEnv("VITE_DEMO", "1");
    serve();
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="delete-account"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="export-account"]').exists()).toBe(false);
    expect(wrapper.text()).not.toContain("Download everything Bonnetje stores about you");
  });

  it("deletes the account after typing the email, then goes to the login page", async () => {
    const db = serve();
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    expect(find('[role="dialog"]')?.textContent).toContain("Type anna@example.com to confirm");
    const confirm = find('[data-test="confirm-delete"]') as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    type('[data-test="delete-confirm"]', "  Anna@Example.com ");
    await settled();
    expect(confirm.disabled).toBe(false);
    confirm.click();
    await settled();
    expect(assign).toHaveBeenCalledWith("/login");
    expect(db.users.some((u) => u.id === USER_A)).toBe(false);
  });

  it.each([
    ["1", "/bonnetje/"],
    [undefined, "/bonnetje/login"],
  ])("goes under the base path after deleting the account (demo %s)", async (demo, target) => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    vi.stubEnv("VITE_DEMO", demo);
    serve();
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    type('[data-test="delete-confirm"]', "anna@example.com");
    await settled();
    (find('[data-test="confirm-delete"]') as HTMLButtonElement).click();
    await settled();
    expect(assign).toHaveBeenCalledWith(target);
  });

  it("deletes the data stored for use without a connection with the account", async () => {
    serve();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign: vi.fn() } as Location);
    const connection = apiConnection();
    const wrapper = await mountPage();
    connection.down = true;
    await expect(request("GET", "/api/me")).resolves.toBeDefined();
    connection.down = false;
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    type('[data-test="delete-confirm"]', "anna@example.com");
    await settled();
    (find('[data-test="confirm-delete"]') as HTMLButtonElement).click();
    await settled();
    connection.down = true;
    await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
  });

  it("uses the display name without an email", async () => {
    serve((db) => {
      db.users[0].email = null;
    });
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    expect(find('[role="dialog"]')?.textContent).toContain("Type Anna to confirm");
  });

  it("also accepts the fixed phrase when the name is only the username", async () => {
    serve((db) => {
      db.users[0].email = null;
      db.users[0].display_name = "";
    });
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    const confirm = find('[data-test="confirm-delete"]') as HTMLButtonElement;
    type('[data-test="delete-confirm"]', "delete my account");
    await settled();
    expect(confirm.disabled).toBe(false);
  });

  it("tells the last admin to make another admin first", async () => {
    serve();
    server.use(http.delete("/api/account", () => HttpResponse.json({ detail: "last_admin", message: "x" }, { status: 409 })));
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    type('[data-test="delete-confirm"]', "anna@example.com");
    await settled();
    (find('[data-test="confirm-delete"]') as HTMLButtonElement).click();
    await settled();
    expect(find('[data-test="delete-error"]')?.textContent).toContain("another user admin");
  });

  it("shows a confirmation the server refuses", async () => {
    serve();
    server.use(
      http.delete("/api/account", () => HttpResponse.json({ detail: "confirmation_mismatch", message: "x" }, { status: 422 })),
    );
    const wrapper = await mountPage();
    await wrapper.find('[data-test="delete-account"]').trigger("click");
    await settled();
    type('[data-test="delete-confirm"]', "anna@example.com");
    await settled();
    (find('[data-test="confirm-delete"]') as HTMLButtonElement).click();
    await settled();
    expect(find('[data-test="delete-error"]')?.textContent).toContain("does not match");
  });
});
