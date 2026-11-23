import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type Router } from "vue-router";
import type { Component } from "vue";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { fixtures } from "../../src/mocks/fixtures";
import { handlers, makeDb } from "../../src/mocks/handlers";
import { accountsOf, MOCK_PASSWORD, SETUP_TOKEN } from "../../src/mocks/accounts";
import type { MockDb } from "../../src/mocks/db";
import type { LoginMethod } from "../../src/api/types";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import LoginPage from "../../src/pages/auth/LoginPage.vue";
import SetupPage from "../../src/pages/auth/SetupPage.vue";
import RegisterPage from "../../src/pages/auth/RegisterPage.vue";
import ResetPasswordPage from "../../src/pages/auth/ResetPasswordPage.vue";

let mounted: VueWrapper | null = null;
let router: Router;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

/** A fresh mock database, changed by `change`, serving the requests of the test. */
function serve(change: (db: MockDb) => void = () => {}): MockDb {
  const db = makeDb(fixtures);
  db.viewer = null;
  change(db);
  server.use(...handlers(db));
  return db;
}

const withMethods = (...methods: LoginMethod[]) => (db: MockDb) => {
  accountsOf(db).methods = methods;
};

function spyAssign() {
  const assign = vi.fn();
  vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
  return assign;
}

/** Like spyAssign, for pages that leave with location.replace so the used link is not in the history. */
function spyReplace() {
  const replace = vi.fn();
  vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, replace } as Location);
  return replace;
}

async function mountAt(page: Component, path: string) {
  router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  mounted = mount(page, { attachTo: document.body, global: { plugins: [router, i18n] } });
  await settled();
  return mounted;
}

async function submit(wrapper: VueWrapper, form: string) {
  await wrapper.find(`[data-test="${form}"]`).trigger("submit");
  await settled();
}

describe("LoginPage", () => {
  it("offers the password form and single sign-on when both are on", async () => {
    serve();
    const wrapper = await mountAt(LoginPage, "/login");
    expect(wrapper.find("h1").text()).toBe("Log in");
    expect(wrapper.find('[data-test="login-form"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="oidc-login"]').attributes("href")).toBe("/auth/login?next=%2F");
    expect(wrapper.find('[data-test="register-link"]').exists()).toBe(false);
    expect(wrapper.find('input[autocomplete="current-password"]').attributes("type")).toBe("password");
  });

  it("logs in and goes to the page it came from", async () => {
    serve();
    const assign = spyAssign();
    const wrapper = await mountAt(LoginPage, "/login?next=%2Freceipts%3Fx%3D1");
    await wrapper.find('input[name="username"]').setValue("anna@example.com");
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD);
    await submit(wrapper, "login-form");
    expect(assign).toHaveBeenCalledWith("/receipts?x=1");
  });

  it("never sends the browser to another site after login", async () => {
    serve();
    const assign = spyAssign();
    const wrapper = await mountAt(LoginPage, "/login?next=%2F%2Fevil.example");
    await wrapper.find('input[name="username"]').setValue("anna");
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD);
    await submit(wrapper, "login-form");
    expect(assign).toHaveBeenCalledWith("/");
  });

  it("says when the username or password is wrong and clears the password", async () => {
    serve();
    const assign = spyAssign();
    const wrapper = await mountAt(LoginPage, "/login");
    await wrapper.find('input[name="username"]').setValue("anna");
    await wrapper.find('input[name="password"]').setValue("nope nope nope");
    await submit(wrapper, "login-form");
    expect(wrapper.find('[data-test="login-error"]').text()).toMatch(/username or password/);
    expect(wrapper.find('[data-test="login-error"]').attributes("role")).toBe("alert");
    expect(wrapper.find<HTMLInputElement>('input[name="password"]').element.value).toBe("");
    expect(assign).not.toHaveBeenCalled();
  });

  it("says how long to wait after too many failed logins", async () => {
    serve((db) => {
      accountsOf(db).failures = 99;
    });
    const wrapper = await mountAt(LoginPage, "/login");
    await wrapper.find('input[name="username"]').setValue("anna");
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD);
    await submit(wrapper, "login-form");
    expect(wrapper.find('[data-test="login-error"]').text()).toContain("5 minutes");
  });

  it("shows only the provider button when local accounts are off", async () => {
    serve(withMethods("oidc"));
    const wrapper = await mountAt(LoginPage, "/login?next=%2Fsettings");
    expect(wrapper.find('[data-test="login-form"]').exists()).toBe(false);
    const button = wrapper.find('[data-test="oidc-login"]');
    expect(button.text()).toBe("Sign in with authentik");
    expect(button.attributes("href")).toBe("/auth/login?next=%2Fsettings");
  });

  it("offers the dev login in dev mode", async () => {
    serve(withMethods("dev"));
    const wrapper = await mountAt(LoginPage, "/login");
    expect(wrapper.find('[data-test="dev-login"]').attributes("href")).toBe("/auth/login?next=%2F");
    expect(wrapper.find('[data-test="login-form"]').exists()).toBe(false);
  });

  it("links to registration when it is open", async () => {
    serve((db) => {
      accountsOf(db).registrationOpen = true;
    });
    const wrapper = await mountAt(LoginPage, "/login");
    expect(wrapper.find('[data-test="register-link"] a').attributes("href")).toBe("/register");
  });

  it("goes to setup while no user exists", async () => {
    serve((db) => {
      db.users = [];
    });
    await mountAt(LoginPage, "/login");
    await settled();
    expect(router.currentRoute.value.path).toBe("/setup");
  });

  it("explains when the server cannot be reached", async () => {
    serve();
    server.use(http.get("/auth/config", () => HttpResponse.error()));
    const wrapper = await mountAt(LoginPage, "/login");
    expect(wrapper.text()).toContain("Could not reach the server");
  });
});

describe("SetupPage", () => {
  const empty = (db: MockDb) => {
    db.users = [];
  };

  async function fill(wrapper: VueWrapper, token: string, password: string) {
    await wrapper.find('input[name="setup-token"]').setValue(token);
    await wrapper.find('input[name="username"]').setValue("root");
    await wrapper.find('input[name="email"]').setValue("root@example.com");
    await wrapper.find('input[name="new-password"]').setValue(password);
  }

  it("creates the first admin and logs in", async () => {
    const db = serve(empty);
    const assign = spyAssign();
    const wrapper = await mountAt(SetupPage, "/setup");
    await fill(wrapper, SETUP_TOKEN, "a long enough password");
    await submit(wrapper, "setup-form");
    expect(assign).toHaveBeenCalledWith("/");
    expect(db.users.map((u) => u.display_name)).toEqual(["root"]);
    expect(accountsOf(db).byUser[db.users[0].id].is_admin).toBe(true);
  });

  it("logs in to the start page under the base path", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    serve(empty);
    const assign = spyAssign();
    const wrapper = await mountAt(SetupPage, "/setup");
    await fill(wrapper, SETUP_TOKEN, "a long enough password");
    await submit(wrapper, "setup-form");
    expect(assign).toHaveBeenCalledWith("/bonnetje/");
  });

  it("refuses a wrong setup token", async () => {
    serve(empty);
    const wrapper = await mountAt(SetupPage, "/setup");
    await fill(wrapper, "wrong", "a long enough password");
    await submit(wrapper, "setup-form");
    expect(wrapper.find('[data-test="setup-error"]').text()).toContain("setup token is not right");
  });

  it.each([
    ["short", "Your password is too short. Use at least 12 characters."],
    ["password1234", "That password is too common. Pick one that is harder to guess."],
    ["root@example.com", "Your password can't be your username, email or name."],
  ])("explains the password rule broken by %j", async (password, message) => {
    serve(empty);
    const wrapper = await mountAt(SetupPage, "/setup");
    await fill(wrapper, SETUP_TOKEN, password);
    await submit(wrapper, "setup-form");
    expect(wrapper.find('[data-test="setup-error"]').text()).toBe(message);
  });

  it("starts a single sign-on setup with the token", async () => {
    serve(empty);
    const assign = spyAssign();
    const wrapper = await mountAt(SetupPage, "/setup");
    await wrapper.find('input[name="setup-token"]').setValue(SETUP_TOKEN);
    await wrapper.find('[data-test="setup-oidc"]').trigger("click");
    await settled();
    expect(assign).toHaveBeenCalledWith("/auth/login");
  });

  it("shows only the single sign-on setup when local accounts are off", async () => {
    serve((db) => {
      empty(db);
      accountsOf(db).methods = ["oidc"];
    });
    const assign = spyAssign();
    const wrapper = await mountAt(SetupPage, "/setup");
    expect(wrapper.find('input[name="username"]').exists()).toBe(false);
    await wrapper.find('input[name="setup-token"]').setValue(SETUP_TOKEN);
    await submit(wrapper, "setup-form");
    expect(assign).toHaveBeenCalledWith("/auth/login");
  });

  it("says when the server is set up already", async () => {
    serve();
    const wrapper = await mountAt(SetupPage, "/setup");
    expect(wrapper.find('[data-test="setup-done"]').text()).toContain("already set up");
    expect(wrapper.find('[data-test="setup-form"]').exists()).toBe(false);
  });
});

describe("RegisterPage", () => {
  const invite = (token: string, used = false) => (db: MockDb) => {
    accountsOf(db).tokens.push({ token, kind: "invite", user_id: null, expires_at: "2026-12-01T00:00:00Z", used });
  };

  async function fill(wrapper: VueWrapper, username: string) {
    await wrapper.find('input[name="username"]').setValue(username);
    await wrapper.find('input[name="new-password"]').setValue("a long enough password");
  }

  it("takes the used invite link out of the address bar", async () => {
    serve(invite("tok1"));
    window.history.replaceState(null, "", "/register/tok1");
    await mountAt(RegisterPage, "/register/tok1");
    expect(window.location.pathname).toBe("/register");
  });

  it("keeps the base path in the address bar and after registering", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    serve(invite("tok1"));
    window.history.replaceState(null, "", "/bonnetje/register/tok1");
    const wrapper = await mountAt(RegisterPage, "/register/tok1");
    expect(window.location.pathname).toBe("/bonnetje/register");
    const replace = spyReplace();
    await fill(wrapper, "carol");
    await submit(wrapper, "register-form");
    expect(replace).toHaveBeenCalledWith("/bonnetje/");
  });

  it("creates an account with an invite and logs in", async () => {
    const db = serve(invite("tok1"));
    const replace = spyReplace();
    const wrapper = await mountAt(RegisterPage, "/register/tok1");
    expect(wrapper.text()).toContain("This invite works until");
    await fill(wrapper, "carol");
    await submit(wrapper, "register-form");
    expect(replace).toHaveBeenCalledWith("/");
    expect(db.users.at(-1)?.display_name).toBe("carol");
    expect(accountsOf(db).tokens[0].used).toBe(true);
  });

  it("explains a used invite before the form is filled in", async () => {
    serve(invite("tok1", true));
    const wrapper = await mountAt(RegisterPage, "/register/tok1");
    expect(wrapper.find('[data-test="register-form"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="register-closed"]').text()).toContain("doesn't work any more");
  });

  it("needs an invite while registration is closed", async () => {
    serve();
    const wrapper = await mountAt(RegisterPage, "/register");
    expect(wrapper.find('[data-test="register-closed"]').text()).toContain("You need an invite");
  });

  it("allows open registration and explains a taken name", async () => {
    serve((db) => {
      accountsOf(db).registrationOpen = true;
    });
    const wrapper = await mountAt(RegisterPage, "/register");
    await fill(wrapper, "anna");
    await submit(wrapper, "register-form");
    expect(wrapper.find('[data-test="register-error"]').text()).toContain("already in use");
  });

  it("explains a username with characters that are not allowed", async () => {
    serve(invite("tok1"));
    const wrapper = await mountAt(RegisterPage, "/register/tok1");
    await fill(wrapper, "not ok!");
    await submit(wrapper, "register-form");
    expect(wrapper.find('[data-test="register-error"]').text()).toContain("only have letters, digits");
  });
});

describe("ResetPasswordPage", () => {
  const link = (token: string) => (db: MockDb) => {
    accountsOf(db).tokens.push({ token, kind: "reset", user_id: db.users[0].id, expires_at: "2026-12-01T00:00:00Z", used: false });
  };

  async function fill(wrapper: VueWrapper, password: string, repeat = password) {
    await wrapper.find('input[name="new-password"]').setValue(password);
    await wrapper.find('input[name="repeat-password"]').setValue(repeat);
  }

  it("takes the used reset link out of the address bar", async () => {
    serve(link("r1"));
    window.history.replaceState(null, "", "/reset-password/r1");
    await mountAt(ResetPasswordPage, "/reset-password/r1");
    expect(window.location.pathname).toBe("/reset-password");
  });

  it("keeps the base path in the address bar and after the reset", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    serve(link("r1"));
    window.history.replaceState(null, "", "/bonnetje/reset-password/r1");
    const wrapper = await mountAt(ResetPasswordPage, "/reset-password/r1");
    expect(window.location.pathname).toBe("/bonnetje/reset-password");
    const replace = spyReplace();
    await fill(wrapper, "a brand new password");
    await submit(wrapper, "reset-form");
    expect(replace).toHaveBeenCalledWith("/bonnetje/");
  });

  it("sets the new password and logs in", async () => {
    const db = serve(link("r1"));
    const replace = spyReplace();
    const wrapper = await mountAt(ResetPasswordPage, "/reset-password/r1");
    await fill(wrapper, "a brand new password");
    await submit(wrapper, "reset-form");
    expect(replace).toHaveBeenCalledWith("/");
    expect(accountsOf(db).byUser[db.users[0].id].password).toBe("a brand new password");
  });

  it("checks that both passwords are the same before sending", async () => {
    const db = serve(link("r1"));
    const wrapper = await mountAt(ResetPasswordPage, "/reset-password/r1");
    await fill(wrapper, "a brand new password", "a brand new passwort");
    await submit(wrapper, "reset-form");
    expect(wrapper.find('[data-test="reset-error"]').text()).toContain("not the same");
    expect(accountsOf(db).tokens[0].used).toBe(false);
  });

  it("explains a password that is too common", async () => {
    serve(link("r1"));
    const wrapper = await mountAt(ResetPasswordPage, "/reset-password/r1");
    await fill(wrapper, "password1234");
    await submit(wrapper, "reset-form");
    expect(wrapper.find('[data-test="reset-error"]').text()).toContain("too common");
  });

  it("explains a link that no longer works", async () => {
    serve();
    const wrapper = await mountAt(ResetPasswordPage, "/reset-password/nope");
    expect(wrapper.find('[data-test="reset-invalid"]').text()).toContain("doesn't work any more");
    expect(wrapper.find('[data-test="reset-form"]').exists()).toBe(false);
  });
});
