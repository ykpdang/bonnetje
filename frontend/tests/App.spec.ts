import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "./network";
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
});
