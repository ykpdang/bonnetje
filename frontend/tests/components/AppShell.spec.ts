import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { apiConnection, settled } from "../network";
import { request } from "../../src/api/client";
import { server } from "../../src/mocks/node";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import AppShell from "../../src/components/AppShell.vue";

/** The rows of an open menu, which is rendered outside the shell. */
const rows = (menu: "account-menu" | "me-sheet") => [
  ...document.body.querySelectorAll<HTMLElement>(`[data-test="${menu}"] a, [data-test="${menu}"] button`),
];
const labels = (menu: "account-menu" | "me-sheet") => rows(menu).map((row) => row.textContent!.trim());

async function mountAt(path: string, isAdmin = false, attach = false) {
  server.use(
    http.get("/api/me", () =>
      HttpResponse.json({ id: "u", email: null, display_name: "Dana", is_admin: isAdmin, households: [] }),
    ),
  );
  // The shell only needs the paths; loading the real pages is slow and not under test.
  const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
  const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
  router.push(path);
  await router.isReady();
  const wrapper = mount(AppShell, {
    global: { plugins: [router, i18n] },
    attachTo: attach ? document.body : undefined,
  });
  mounted.push(wrapper);
  return wrapper;
}

/** Open the menu behind a button and wait for it to show. */
async function open(wrapper: VueWrapper, button: "account-button" | "me-button") {
  await settled();
  await wrapper.find(`[data-test="${button}"]`).trigger("click");
  await settled();
}

const tabs = (wrapper: VueWrapper) => wrapper.findAll('[data-test="top-bar"] a').map((a) => a.text());
const slots = (wrapper: VueWrapper) =>
  wrapper.findAll('[data-test="bottom-bar"] > a, [data-test="bottom-bar"] > button');

/** Shells to unmount after each test; a mounted shell keeps watching the sync state. */
const mounted: VueWrapper[] = [];

afterEach(() => {
  i18n.global.locale.value = "en";
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  vi.restoreAllMocks();
});

describe("AppShell", () => {
  it("has four tabs, for admins too", async () => {
    for (const admin of [false, true]) {
      const wrapper = await mountAt("/", admin);
      await settled();
      expect(tabs(wrapper)).toEqual(["Overview", "Insights", "Receipts", "Products"]);
    }
  });

  it("marks only the current tab as active", async () => {
    const wrapper = await mountAt("/receipts/5");
    for (const a of wrapper.findAll("a")) {
      expect(a.attributes("aria-current") === "page").toBe(a.text() === "Receipts");
    }
  });

  it("activates Overview only on the root path", async () => {
    const wrapper = await mountAt("/");
    const active = wrapper.findAll("a").filter((a) => a.attributes("aria-current") === "page").map((a) => a.text());
    expect(active).toEqual(["Overview", "Overview"]);
  });

  it("keeps the scope and period on Overview, Insights and Receipts, and only the scope on Products", async () => {
    const wrapper = await mountAt("/receipts/5?scope=household:h1&period=week&date=2026-11-02&x=1");
    const hrefs = (label: string) =>
      wrapper.findAll("a").filter((a) => a.text() === label).map((a) => a.attributes("href"));
    const kept = "scope=household:h1&period=week&date=2026-11-02";
    expect(hrefs("Overview")).toEqual([`/?${kept}`, `/?${kept}`]);
    expect(hrefs("Insights")).toEqual([`/insights?${kept}`, `/insights?${kept}`]);
    expect(hrefs("Receipts")).toEqual([`/receipts?${kept}`, `/receipts?${kept}`]);
    expect(hrefs("Products")).toEqual(["/products?scope=household:h1", "/products?scope=household:h1"]);
  });

  it("keeps the bottom bar clear of the phone's home indicator", async () => {
    const wrapper = await mountAt("/");
    const bar = wrapper.find('[data-test="bottom-bar"]');
    expect(bar.classes().join(" ")).toContain("safe-area-inset-bottom");
  });

  it("has five slots in the bottom bar, with labels that fit 72 px at normal text size", async () => {
    const wrapper = await mountAt("/");
    const names = slots(wrapper).map((a) => a.text());
    expect(names).toEqual(["Overview", "Insights", "Receipts", "Products", "Me"]);
    for (const name of names) expect(name.length).toBeLessThanOrEqual(9);
    for (const slot of slots(wrapper)) expect(slot.classes()).toContain("text-xs");
  });

  it("has the same five slots for admins, and short Dutch labels", async () => {
    i18n.global.locale.value = "nl";
    const admin = await mountAt("/", true);
    await settled();
    const names = slots(admin).map((a) => a.text());
    expect(names).toEqual(["Overzicht", "Inzichten", "Bonnetjes", "Producten", "Ik"]);
    for (const name of names) expect(name.length).toBeLessThanOrEqual(9);
  });

  describe("the account menu", () => {
    it("shows the user's name on its button, and Account until it is known", async () => {
      const wrapper = await mountAt("/");
      const button = wrapper.find('[data-test="account-button"]');
      expect(button.text()).toBe("Account");
      await settled();
      expect(button.text()).toBe("Dana");
      expect(button.find("span").classes()).toContain("truncate");
    });

    it("lists the other pages and Log out", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "account-button");
      expect(labels("account-menu")).toEqual(["Categories", "Households", "Settings", "Log out"]);
    });

    it("lists Admin last before Log out for admins", async () => {
      const admin = await mountAt("/admin", true, true);
      await open(admin, "account-button");
      expect(labels("account-menu")).toEqual(["Categories", "Households", "Settings", "Admin", "Log out"]);
      expect(rows("account-menu")[3].getAttribute("aria-current")).toBe("page");
    });

    it("has rows at least 44 px high", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "account-button");
      for (const row of rows("account-menu")) expect(row.className).toContain("min-h-[44px]");
    });

    it("closes on Escape and gives the focus back to its button", async () => {
      const user = await mountAt("/", false, true);
      const button = user.find('[data-test="account-button"]');
      (button.element as HTMLElement).focus();
      await open(user, "account-button");
      expect(rows("account-menu").length).toBeGreaterThan(0);
      document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await settled();
      expect(rows("account-menu")).toHaveLength(0);
      expect(document.activeElement).toBe(button.element);
    });

    it("closes when a page is chosen", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "account-button");
      rows("account-menu")[2].click();
      await settled();
      expect(rows("account-menu")).toHaveLength(0);
    });
  });

  it("closes both menus when the page you are on is chosen", async () => {
    for (const [button, menu] of [["account-button", "account-menu"], ["me-button", "me-sheet"]] as const) {
      const user = await mountAt("/settings", false, true);
      await open(user, button);
      rows(menu)[2].click();
      await settled();
      expect(rows(menu), menu).toHaveLength(0);
      user.unmount();
      mounted.splice(0);
    }
  });

  it("shows Account on the button of a user without a name", async () => {
    server.use(
      http.get("/api/me", () => HttpResponse.json({ id: "u", email: null, display_name: "", is_admin: false, households: [] })),
    );
    const stubbed = routes.map((r) => ({ ...r, component: { render: () => null } }) as RouteRecordRaw);
    const router = createRouter({ history: createMemoryHistory(), routes: stubbed });
    router.push("/");
    await router.isReady();
    const wrapper = mount(AppShell, { global: { plugins: [router, i18n] } });
    mounted.push(wrapper);
    await settled();
    expect(wrapper.find('[data-test="account-button"]').text()).toBe("Account");
  });

  describe("the Me sheet", () => {
    it("lists the other pages and Log out, labelled", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "me-button");
      expect(labels("me-sheet")).toEqual(["Categories", "Households", "Settings", "Log out"]);
      const dialog = document.body.querySelector('[role="dialog"]')!;
      expect(document.getElementById(dialog.getAttribute("aria-labelledby")!)?.textContent).toBe("Me");
      expect(user.find('[data-test="me-button"]').attributes("aria-expanded")).toBe("true");
    });

    it("has rows at least 44 px high", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "me-button");
      for (const row of rows("me-sheet")) expect(row.className).toContain("min-h-[44px]");
    });

    it("closes on Escape and gives the focus back to Me", async () => {
      const user = await mountAt("/", false, true);
      const me = user.find('[data-test="me-button"]');
      (me.element as HTMLElement).focus();
      await open(user, "me-button");
      expect(document.body.querySelector('[role="dialog"]')!.contains(document.activeElement)).toBe(true);
      document.body.querySelector('[role="dialog"]')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await settled();
      expect(rows("me-sheet")).toHaveLength(0);
      expect(document.activeElement).toBe(me.element);
    });

    it("closes when a page is chosen", async () => {
      const user = await mountAt("/", false, true);
      await open(user, "me-button");
      rows("me-sheet")[2].click();
      await settled();
      expect(rows("me-sheet")).toHaveLength(0);
    });
  });

  it("marks the name button and Me as current for the pages in the menu, and only those", async () => {
    const cases = [["/settings", true], ["/categories", true], ["/households/x", true], ["/admin", true], ["/receipts", false], ["/", false]] as const;
    for (const [path, inside] of cases) {
      const wrapper = await mountAt(path, true);
      await settled();
      for (const button of ["account-button", "me-button"]) {
        expect(wrapper.find(`[data-test="${button}"]`).attributes("aria-current") === "page", `${path} ${button}`).toBe(inside);
      }
      const bar = slots(wrapper).filter((a) => a.element.tagName === "A" && a.attributes("aria-current") === "page");
      expect(bar.length, path).toBe(inside ? 0 : 1);
    }
  });

  describe("Log out", () => {
    it("replaces the page with the returned redirect", async () => {
      const replace = vi.fn();
      vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, replace } as Location);
      server.use(http.post("/auth/logout", () => HttpResponse.json({ redirect: "/bye" })));
      const user = await mountAt("/", false, true);
      await open(user, "account-button");
      document.body.querySelector<HTMLElement>('[data-test="account-menu"] [data-test="menu-logout"]')!.click();
      await settled();
      expect(replace).toHaveBeenCalledWith("/bye");
    });

    it("ends on the start page under the base path in the demo, whose server is the mock", async () => {
      vi.stubEnv("BASE_URL", "/bonnetje/");
      const replace = vi.fn();
      vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, replace } as Location);
      const user = await mountAt("/", false, true);
      await open(user, "account-button");
      document.body.querySelector<HTMLElement>('[data-test="account-menu"] [data-test="menu-logout"]')!.click();
      await settled();
      expect(replace).toHaveBeenCalledWith("/bonnetje/");
    });

    it("deletes the data stored for use without a connection", async () => {
      vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, replace: vi.fn() } as Location);
      server.use(http.post("/auth/logout", () => HttpResponse.json({ redirect: "/bye" })));
      const user = await mountAt("/", false, true);
      const connection = apiConnection();
      await open(user, "account-button");
      connection.down = true;
      await expect(request("GET", "/api/me")).resolves.toMatchObject({ id: "u" });
      connection.down = false;
      document.body.querySelector<HTMLElement>('[data-test="account-menu"] [data-test="menu-logout"]')!.click();
      await settled();
      connection.down = true;
      await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
    });

    it("says so when it fails, and keeps the menu open", async () => {
      server.use(http.post("/auth/logout", () => new HttpResponse(null, { status: 500 })));
      const user = await mountAt("/", false, true);
      await open(user, "me-button");
      document.body.querySelector<HTMLElement>('[data-test="me-sheet"] [data-test="menu-logout"]')!.click();
      await settled();
      expect(document.body.querySelector('[data-test="me-sheet"] [data-test="logout-error"]')?.textContent).toContain(
        "Could not log out",
      );
      expect(rows("me-sheet").length).toBeGreaterThan(0);
    });
  });
});
