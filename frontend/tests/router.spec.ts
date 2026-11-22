import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { reloadOnChunkError, routes, setTitles } from "../src/router";

const Blank = { render: () => null };

afterEach(() => {
  sessionStorage.clear();
});

describe("page titles", () => {
  it("names each page in the document title", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: routes.map((r) => ({ ...r, component: Blank }) as typeof r),
    });
    setTitles(router);
    await router.push("/receipts");
    expect(document.title).toBe("Receipts · Bonnetje");
    await router.push("/settings");
    expect(document.title).toBe("Settings · Bonnetje");
    await router.push("/");
    expect(document.title).toBe("Overview · Bonnetje");
  });
});

describe("unknown addresses", () => {
  it("land on the not-found page", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: routes.map((r) => ({ ...r, component: Blank }) as typeof r),
    });
    setTitles(router);
    await router.push("/no/such/page");
    expect(router.currentRoute.value.name).toBe("not-found");
    expect(document.title).toBe("Page not found · Bonnetje");
  });
});

describe("reloadOnChunkError", () => {
  const brokenRouter = () =>
    createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/", component: Blank },
        {
          path: "/broken",
          component: () => Promise.reject(new TypeError("Failed to fetch dynamically imported module: /assets/x.js")),
        },
        { path: "/other", component: () => Promise.reject(new Error("something else")) },
      ],
    });

  it("reloads the page once when a page's code is gone after a deploy", async () => {
    const reload = vi.fn();
    const router = brokenRouter();
    reloadOnChunkError(router, reload);
    await router.push("/broken").catch(() => undefined);
    expect(reload).toHaveBeenCalledWith("/broken");

    // The reloaded page fails again: no second reload.
    const again = brokenRouter();
    reloadOnChunkError(again, reload);
    await again.push("/broken").catch(() => undefined);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("allows a reload again after a page loaded", async () => {
    const reload = vi.fn();
    const router = brokenRouter();
    reloadOnChunkError(router, reload);
    await router.push("/broken").catch(() => undefined);
    await router.push("/");
    await router.push("/broken").catch(() => undefined);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("ignores other errors", async () => {
    const reload = vi.fn();
    const router = brokenRouter();
    reloadOnChunkError(router, reload);
    await router.push("/other").catch(() => undefined);
    expect(reload).not.toHaveBeenCalled();
  });
});
