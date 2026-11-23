import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "./network";
import { request } from "../src/api/client";
import { server } from "../src/mocks/node";
import { fixtures } from "../src/mocks/fixtures";
import { handlers, makeDb } from "../src/mocks/handlers";
import { i18n } from "../src/i18n";
import { routes } from "../src/router";
import App from "../src/App.vue";

let mounted: VueWrapper | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

async function mountAt(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  router.push(path);
  await router.isReady();
  mounted = mount(App, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
  await settled();
  return mounted;
}

describe("App", () => {
  it("shows login pages without the navigation and without asking for the user", async () => {
    const db = makeDb(fixtures);
    db.viewer = null;
    server.use(...handlers(db));
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, pathname: "/login", assign } as Location);
    const paths: string[] = [];
    const seen = ({ request }: { request: Request }) => void paths.push(new URL(request.url).pathname);
    server.events.on("request:start", seen);
    try {
      const wrapper = await mountAt("/login");
      expect(wrapper.find("h1").text()).toBe("Log in");
      expect(wrapper.find('nav[aria-label="Main navigation"]').exists()).toBe(false);
      expect(paths).toEqual(["/auth/config"]);
      expect(assign).not.toHaveBeenCalled();
    } finally {
      server.events.removeListener("request:start", seen);
    }
  });

  it("shows other pages in the app shell", async () => {
    const wrapper = await mountAt("/settings");
    expect(wrapper.find('nav[aria-label="Main navigation"]').exists()).toBe(true);
  });

  it("shows nothing of the app while sending a logged-out visitor to log in", async () => {
    const db = makeDb(fixtures);
    db.viewer = null;
    server.use(...handlers(db));
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, pathname: "/", assign } as Location);
    const wrapper = await mountAt("/");
    expect(assign).toHaveBeenCalled();
    expect(wrapper.find('nav[aria-label="Main navigation"]').exists()).toBe(false);
    expect(wrapper.find("main").exists()).toBe(false);
  });

  it("shows the app shell when loading the user fails for another reason", async () => {
    server.use(http.get("/api/me", () => HttpResponse.json({ detail: "internal" }, { status: 500 })));
    const wrapper = await mountAt("/settings");
    expect(wrapper.find('nav[aria-label="Main navigation"]').exists()).toBe(true);
  });

  describe("demo banner", () => {
    const banner = (wrapper: VueWrapper) => wrapper.find('[data-test="demo-banner"]');

    it.each(["/settings", "/login"])("shows on %s in the demo, with a link to the repo", async (path) => {
      vi.stubEnv("VITE_DEMO", "1");
      const wrapper = await mountAt(path);
      expect(banner(wrapper).text()).toContain("Demo with made-up data. Changes are not saved.");
      expect(banner(wrapper).find("a").attributes("href")).toBe("https://github.com/ykpdang/bonnetje");
    });

    it.each(["/settings", "/login"])("is not on %s outside the demo", async (path) => {
      const wrapper = await mountAt(path);
      expect(banner(wrapper).exists()).toBe(false);
    });
  });

  it("starts without a connection with the stored user, without sending the browser to log in", async () => {
    const me = { id: "u", email: null, display_name: "Stored Dana", username: null, is_admin: false, households: [] };
    server.use(http.get("/api/me", () => HttpResponse.json(me)));
    await request("GET", "/api/me");
    server.use(http.all("*", () => HttpResponse.error()));
    const assign = vi.fn();
    const replace = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, pathname: "/", assign, replace } as Location);
    const wrapper = await mountAt("/");
    expect(wrapper.find('[data-test="account-button"]').text()).toContain("Stored Dana");
    expect(assign).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
  });
});
