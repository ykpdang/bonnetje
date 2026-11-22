import { afterEach, describe, expect, it, vi } from "vitest";
import { DOMWrapper, mount, type VueWrapper } from "@vue/test-utils";
import { HttpResponse, http } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures, USER_B } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { accountsOf } from "../../src/mocks/accounts";
import { appSettingsOf } from "../../src/mocks/appSettings";
import type { MockDb } from "../../src/mocks/db";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import AdminPage from "../../src/pages/AdminPage.vue";

const USER_C = "44444444-4444-4444-4444-444444444444";
const USER_D = "55555555-5555-5555-5555-555555555555";

let mounted: VueWrapper | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

function serve(change: (db: MockDb) => void = () => {}): MockDb {
  const db = makeDb(fixtures);
  accountsOf(db);
  change(db);
  server.use(...handlers(db));
  return db;
}

async function mountPage() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push("/admin");
  await router.isReady();
  mounted = mount(AdminPage, { attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

const body = () => new DOMWrapper(document.body);

function userRow(wrapper: VueWrapper, name: string) {
  const row = wrapper.findAll('[data-test="user"]').find((r) => r.find('[data-test="user-name"]').text() === name);
  if (!row) throw new Error(`no row for ${name}`);
  return row;
}

async function typeInto(selector: string, value: string) {
  await body().find(selector).setValue(value);
  await settled();
}

async function clickIn(selector: string) {
  (document.body.querySelector(selector) as HTMLButtonElement).click();
  await settled();
}

/** Add a local user C and an unused OIDC-only user D with the same email. */
function twoCarols(db: MockDb) {
  db.users.push(
    { id: USER_C, email: "carol@example.com", display_name: "Carol" },
    { id: USER_D, email: "Carol@example.com", display_name: "Carol (SSO)" },
  );
  const accounts = accountsOf(db);
  const base = { is_admin: false, disabled: false, created_at: db.now, last_login_at: null, last_job: null };
  accounts.byUser[USER_C] = { ...base, username: "carol", password: "a long enough password", oidc: false };
  accounts.byUser[USER_D] = { ...base, username: null, password: null, oidc: true };
}

describe("AdminPage", () => {
  it("is only for admins", async () => {
    serve((db) => {
      db.viewer = USER_B;
    });
    const wrapper = await mountPage();
    expect(wrapper.find('[data-test="admin-forbidden"]').text()).toContain("admins");
    expect(wrapper.find('[data-test="user-list"]').exists()).toBe(false);
  });

  it("lists users with how they log in and how their syncs go", async () => {
    serve();
    const wrapper = await mountPage();
    const anna = userRow(wrapper, "Anna");
    expect(anna.text()).toContain("You");
    expect(anna.find('[data-test="badge-admin"]').exists()).toBe(true);
    expect(anna.find('[data-test="user-methods"]').text()).toBe("Password");
    expect(anna.find('[data-test="user-ah"]').text()).toBe("Linked");
    expect(anna.text()).toContain("anna · anna@example.com");
    // Admins cannot turn off, demote or delete themselves.
    expect(anna.find('[data-test="toggle-disabled"]').exists()).toBe(false);
    expect(anna.find('[data-test="delete-user"]').exists()).toBe(false);

    const ben = userRow(wrapper, "Ben");
    expect(ben.find('[data-test="user-methods"]').text()).toBe("Single sign-on");
    expect(ben.find('[data-test="user-ah"]').text()).toBe("Not linked");
    expect(ben.find('[data-test="user-sync-error"]').text()).toContain("AH answered 503");
    expect(ben.find('[data-test="password-link"]').exists()).toBe(false);
  });

  it("never shows receipts or amounts", async () => {
    serve();
    const wrapper = await mountPage();
    expect(wrapper.text()).not.toContain("€");
  });

  it("adds a user and shows the link to copy", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const db = serve();
    const wrapper = await mountPage();
    await wrapper.find('[data-test="open-create"]').trigger("click");
    await settled();
    await typeInto('[role="dialog"] input[name="username"]', "dave");
    await typeInto('[role="dialog"] input[name="email"]', "dave@example.com");
    await clickIn('[data-test="create-submit"]');

    expect(userRow(wrapper, "dave").find('[data-test="user-methods"]').text()).toContain("password not set");
    const url = (document.body.querySelector('[data-test="copy-link-url"]') as HTMLInputElement).value;
    expect(url).toMatch(/\/reset-password\/[0-9a-f]+$/);
    expect(body().find('[data-test="link-expires"]').text()).toContain("Works once");
    await clickIn('[data-test="copy-link"]');
    expect(writeText).toHaveBeenCalledWith(url);
    expect(body().find('[role="dialog"]').text()).toContain("Copied");
    expect(db.users.some((u) => u.display_name === "dave")).toBe(true);
  });

  it("explains a taken username when adding a user", async () => {
    serve();
    const wrapper = await mountPage();
    await wrapper.find('[data-test="open-create"]').trigger("click");
    await settled();
    await typeInto('[role="dialog"] input[name="username"]', "anna");
    await clickIn('[data-test="create-submit"]');
    expect(body().find('[data-test="create-error"]').text()).toContain("already in use");
  });

  it("turns a user off and on, and makes them admin", async () => {
    serve();
    const wrapper = await mountPage();
    await userRow(wrapper, "Ben").find('[data-test="toggle-disabled"]').trigger("click");
    await settled();
    expect(userRow(wrapper, "Ben").find('[data-test="badge-disabled"]').text()).toBe("Turned off");
    expect(userRow(wrapper, "Ben").find('[data-test="toggle-disabled"]').text()).toBe("Turn on");

    await userRow(wrapper, "Ben").find('[data-test="toggle-admin"]').trigger("click");
    await settled();
    expect(userRow(wrapper, "Ben").find('[data-test="badge-admin"]').exists()).toBe(true);
    expect(userRow(wrapper, "Ben").find('[data-test="toggle-admin"]').text()).toBe("Remove admin");
  });

  it("deletes a user only after their name is typed", async () => {
    const db = serve();
    const wrapper = await mountPage();
    await userRow(wrapper, "Ben").find('[data-test="delete-user"]').trigger("click");
    await settled();
    const submit = document.body.querySelector('[data-test="delete-user-submit"]') as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await typeInto('[data-test="delete-user-confirm"]', "ben");
    expect(submit.disabled).toBe(true);
    await typeInto('[data-test="delete-user-confirm"]', "Ben");
    expect(submit.disabled).toBe(false);
    await clickIn('[data-test="delete-user-submit"]');
    expect(wrapper.findAll('[data-test="user-name"]').map((n) => n.text())).toEqual(["Anna"]);
    expect(db.users.map((u) => u.display_name)).toEqual(["Anna"]);
  });

  it("makes a password reset link", async () => {
    serve();
    const wrapper = await mountPage();
    await userRow(wrapper, "Anna").find('[data-test="password-link"]').trigger("click");
    await settled();
    expect(body().find('[role="dialog"]').text()).toContain("Password reset link for Anna");
    expect((document.body.querySelector('[data-test="copy-link-url"]') as HTMLInputElement).value).toContain(
      "/reset-password/",
    );
  });

  it("creates an invite for the chosen number of days", async () => {
    serve();
    const wrapper = await mountPage();
    await wrapper.find('[data-test="open-invite"]').trigger("click");
    await settled();
    await typeInto('[data-test="invite-days"]', "40");
    expect((document.body.querySelector('[data-test="invite-submit"]') as HTMLButtonElement).disabled).toBe(true);
    await typeInto('[data-test="invite-days"]', "14");
    await clickIn('[data-test="invite-submit"]');
    expect((document.body.querySelector('[data-test="copy-link-url"]') as HTMLInputElement).value).toMatch(
      /\/register\/[0-9a-f]+$/,
    );
    expect(body().find('[data-test="link-expires"]').text()).toContain("5 Dec 2026");
  });

  it("explains that invites need local accounts", async () => {
    serve((db) => {
      accountsOf(db).methods = ["oidc"];
    });
    const wrapper = await mountPage();
    await wrapper.find('[data-test="open-invite"]').trigger("click");
    await settled();
    await clickIn('[data-test="invite-submit"]');
    expect(body().find('[data-test="invite-error"]').text()).toMatch(/password.*turned off/);
  });

  async function deleteUser(wrapper: VueWrapper, name: string) {
    await userRow(wrapper, name).find('[data-test="delete-user"]').trigger("click");
    await settled();
    await typeInto('[data-test="delete-user-confirm"]', name);
    await clickIn('[data-test="delete-user-submit"]');
    // The dialog hands focus back after it has closed.
    await new Promise((resolve) => setTimeout(resolve, 10));
    await settled();
  }

  it("moves focus to the next user after a delete", async () => {
    serve(twoCarols);
    const wrapper = await mountPage();
    await deleteUser(wrapper, "Ben");
    expect(document.activeElement).toBe(userRow(wrapper, "Carol").element);
  });

  it("moves focus to the users heading after deleting the last user", async () => {
    serve();
    const wrapper = await mountPage();
    await deleteUser(wrapper, "Ben");
    expect(document.activeElement?.tagName).toBe("H2");
    expect(document.activeElement?.textContent).toBe("Users");
  });

  it("puts the registration box back when saving it fails", async () => {
    serve();
    server.use(http.patch("*/api/admin/settings", () => HttpResponse.json({ detail: "boom", message: "x" }, { status: 500 })));
    const wrapper = await mountPage();
    const box = wrapper.find('[data-test="registration-open"]');
    await box.setValue(true);
    await settled();
    expect((box.element as HTMLInputElement).checked).toBe(false);
    expect(wrapper.find('[data-test="admin-error"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="registration-saved"]').exists()).toBe(false);
  });

  it("opens and closes registration", async () => {
    const db = serve();
    const wrapper = await mountPage();
    const box = wrapper.find('[data-test="registration-open"]');
    expect((box.element as HTMLInputElement).checked).toBe(false);
    await box.setValue(true);
    await settled();
    expect(accountsOf(db).registrationOpen).toBe(true);
    expect(wrapper.find('[data-test="registration-saved"]').text()).toContain("Anyone");
  });

  async function openCarolsLink(wrapper: VueWrapper) {
    await userRow(wrapper, "Carol").find('[data-test="link-oidc"]').trigger("click");
    await settled();
  }

  async function confirmLink(username: string, email: string) {
    await typeInto('[data-test="link-confirm-username"]', username);
    await typeInto('[data-test="link-confirm-email"]', email);
  }

  const linkSubmit = () => document.body.querySelector('[data-test="link-submit"]') as HTMLButtonElement;

  it("links an unused single sign-on account once the admin types both names", async () => {
    const db = serve(twoCarols);
    const wrapper = await mountPage();
    // Only a local account without single sign-on gets the button.
    expect(userRow(wrapper, "Ben").find('[data-test="link-oidc"]').exists()).toBe(false);
    await openCarolsLink(wrapper);
    expect((document.body.querySelector('[data-test="link-target"]') as HTMLSelectElement).value).toBe(USER_D);
    expect(body().find('[data-test="link-warning"]').text()).toContain("belong to the same person");
    expect(body().find('[data-test="link-warning"]').text()).toContain("verified the email address");
    expect(linkSubmit().disabled).toBe(true);
    await typeInto('[data-test="link-confirm-username"]', "carol");
    expect(linkSubmit().disabled).toBe(true);
    await typeInto('[data-test="link-confirm-email"]', "Carol@example.com");
    expect(linkSubmit().disabled).toBe(false);
    await clickIn('[data-test="link-submit"]');
    expect(userRow(wrapper, "Carol").find('[data-test="user-methods"]').text()).toBe("Password, Single sign-on");
    expect(wrapper.findAll('[data-test="user-name"]').map((n) => n.text())).not.toContain("Carol (SSO)");
    expect(db.users.some((u) => u.id === USER_D)).toBe(false);
  });

  it("sends what the admin typed and explains a wrong confirmation", async () => {
    const db = serve(twoCarols);
    const sent: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/link-oidc")) sent.push(await request.clone().json());
    });
    const wrapper = await mountPage();
    await openCarolsLink(wrapper);
    await confirmLink("someone", "carol@example.com");
    await clickIn('[data-test="link-submit"]');
    server.events.removeAllListeners();
    expect(sent).toEqual([{ oidc_user_id: USER_D, confirm_username: "someone", confirm_email: "carol@example.com" }]);
    expect(body().find('[data-test="link-error"]').text()).toContain("does not match");
    expect(db.users.some((u) => u.id === USER_D)).toBe(true);
  });

  it("explains why accounts with different emails cannot be linked", async () => {
    serve(twoCarols);
    const wrapper = await mountPage();
    await openCarolsLink(wrapper);
    await body().find('[data-test="link-target"]').setValue(USER_B);
    await confirmLink("carol", "ben@example.com");
    await clickIn('[data-test="link-submit"]');
    expect(body().find('[data-test="link-error"]').text()).toContain("same email");
  });

  it("explains that the single sign-on email must be verified", async () => {
    serve((db) => {
      twoCarols(db);
      accountsOf(db).byUser[USER_D].email_verified = false;
    });
    const wrapper = await mountPage();
    await openCarolsLink(wrapper);
    await confirmLink("carol", "carol@example.com");
    await clickIn('[data-test="link-submit"]');
    expect(body().find('[data-test="link-error"]').text()).toBe(
      "The single sign-on provider has not verified that account's email address.",
    );
  });

  it("shows sync health and AH data that could not be read", async () => {
    serve();
    const wrapper = await mountPage();
    const counts = wrapper.find('[data-test="health-counts"]').text();
    expect(counts).toContain("Linked AH accounts");
    expect(counts).toContain("Failed last week1");
    const rows = wrapper.findAll('[data-test="health-formats"] tbody tr');
    expect(rows).toHaveLength(2);
    expect(rows[1].text()).toContain("missing priceV2");
    expect(rows[1].text()).toContain("unknown");
    expect(wrapper.find('[data-test="health-errors"]').text()).toContain("Ben");
    expect(wrapper.find('[data-test="health-errors"]').text()).toContain("AH answered 503");
  });
});

describe("app settings", () => {
  const NAMES = [
    "sync_hour",
    "auth_local",
    "session_days",
    "notifications_enabled",
    "notifications_allow_private",
    "notifications_max_targets",
    "catalogue_enabled",
    "catalogue_interval_days",
    "catalogue_requests_per_day",
    "similar_requests_per_day",
    "assortment_requests_per_day",
  ];
  const input = (name: string) => body().find(`[data-test="app-setting-input-${name}"]`);

  it("shows each setting with its value", async () => {
    serve();
    const wrapper = await mountPage();
    const panel = wrapper.find('[data-test="app-settings"]');
    for (const name of NAMES) expect(panel.find(`[data-test="app-setting-${name}"]`).exists()).toBe(true);
    expect((input("sync_hour").element as HTMLInputElement).value).toBe("6");
    expect((input("catalogue_enabled").element as HTMLInputElement).checked).toBe(true);
  });

  it("shows a setting set on the server as locked", async () => {
    serve((db) => {
      appSettingsOf(db).env.sync_hour = 7;
    });
    await mountPage();
    expect((input("sync_hour").element as HTMLInputElement).disabled).toBe(true);
    const row = body().find('[data-test="app-setting-sync_hour"]').text();
    expect(row).toContain("BONNETJE_SYNC_HOUR");
    expect(row).toContain("7");
  });

  it("saves only what changed", async () => {
    const db = serve();
    await mountPage();
    await typeInto('[data-test="app-setting-input-sync_hour"]', "8");
    await clickIn('[data-test="app-settings-save"]');
    expect(appSettingsOf(db).saved).toEqual({ sync_hour: 8 });
    expect(body().find('[data-test="app-settings-saved"]').attributes("role")).toBe("status");
  });

  it("goes back to the default", async () => {
    const db = serve((d) => {
      appSettingsOf(d).saved.session_days = 7;
    });
    await mountPage();
    expect((input("session_days").element as HTMLInputElement).value).toBe("7");
    await clickIn('[data-test="app-setting-default-session_days"]');
    expect(appSettingsOf(db).saved.session_days).toBeUndefined();
    expect((input("session_days").element as HTMLInputElement).value).toBe("30");
  });

  it("refuses a number out of range", async () => {
    serve();
    await mountPage();
    await typeInto('[data-test="app-setting-input-sync_hour"]', "24");
    expect((body().find('[data-test="app-settings-save"]').element as HTMLButtonElement).disabled).toBe(true);
    expect(input("sync_hour").attributes("aria-invalid")).toBe("true");
  });

  it("explains why local accounts stay on", async () => {
    const db = serve();
    await mountPage();
    await input("auth_local").setValue(false);
    await settled();
    await clickIn('[data-test="app-settings-save"]');
    expect(body().find('[data-test="app-settings-error"]').text()).toContain(
      "Log in with single sign-on on your own account first",
    );
    expect((input("auth_local").element as HTMLInputElement).checked).toBe(true);
    expect(appSettingsOf(db).saved.auth_local).toBeUndefined();
  });

  it("keeps edits in other rows when one goes back to the default", async () => {
    serve((d) => {
      appSettingsOf(d).saved.session_days = 7;
    });
    await mountPage();
    await typeInto('[data-test="app-setting-input-sync_hour"]', "8");
    await clickIn('[data-test="app-setting-default-session_days"]');
    expect((input("sync_hour").element as HTMLInputElement).value).toBe("8");
    expect((input("session_days").element as HTMLInputElement).value).toBe("30");
  });

  it("hides the saved message when the admin edits again", async () => {
    serve();
    await mountPage();
    await typeInto('[data-test="app-setting-input-sync_hour"]', "8");
    await clickIn('[data-test="app-settings-save"]');
    expect(body().find('[data-test="app-settings-saved"]').exists()).toBe(true);
    await typeInto('[data-test="app-setting-input-sync_hour"]', "9");
    expect(body().find('[data-test="app-settings-saved"]').exists()).toBe(false);
  });

  it("names the lowest value for a number without a maximum", async () => {
    serve();
    await mountPage();
    await typeInto('[data-test="app-setting-input-catalogue_interval_days"]', "0");
    expect(body().find('[data-test="app-setting-catalogue_interval_days"]').text()).toContain("1 or more");
  });
});
