import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { i18n } from "../src/i18n";
import { routes } from "../src/router";
import App from "../src/App.vue";
import { pwaOptions } from "../vite.config";

describe("pwa", () => {
  it("manifest fields", () => {
    expect(pwaOptions.registerType).toBe("autoUpdate");
    expect(pwaOptions.manifest).toMatchObject({
      name: "Bonnetje",
      short_name: "Bonnetje",
      display: "standalone",
      start_url: "/",
    });
    const deny = pwaOptions.workbox?.navigateFallbackDenylist ?? [];
    expect(deny.some((re) => re.test("/api/lines"))).toBe(true);
    expect(deny.some((re) => re.test("/auth/login"))).toBe(true);
    expect(deny.some((re) => re.test("/receipts"))).toBe(false);
    expect(pwaOptions.workbox?.runtimeCaching).toBeUndefined();
    expect(pwaOptions.workbox?.globPatterns?.join()).not.toContain("mockServiceWorker");
  });

  it("theme color follows light and dark mode", () => {
    const html = readFileSync("index.html", "utf8");
    const tokens = readFileSync("src/theme/tokens.css", "utf8");
    const gray = (n: number) => tokens.match(new RegExp(`--color-gray-${n}: (#[0-9a-f]{6});`))![1];
    expect(html).toContain(
      `<meta name="theme-color" content="${gray(50)}" media="(prefers-color-scheme: light)" />`,
    );
    expect(html).toContain(
      `<meta name="theme-color" content="${gray(950)}" media="(prefers-color-scheme: dark)" />`,
    );
    expect(html).toContain("viewport-fit=cover");
  });

  it("index.html has no inline scripts, which the Content-Security-Policy refuses", () => {
    const html = readFileSync("index.html", "utf8");
    const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)];
    expect(scripts.length).toBeGreaterThan(0);
    for (const [, attrs, body] of scripts) {
      expect(attrs).toMatch(/\bsrc=/);
      expect(body.trim()).toBe("");
    }
    expect(html).toContain('<script src="/theme-init.js"></script>');
    expect(readFileSync("public/theme-init.js", "utf8")).toContain('"bonnetje:theme"');
  });

  it("offline banner", async () => {
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push("/settings");
    await router.isReady();
    const wrapper = mount(App, { global: { plugins: [router, i18n], stubs: { EChart: true } } });
    await flushPromises();
    expect(wrapper.text()).not.toContain("You're offline");
    window.dispatchEvent(new Event("offline"));
    await flushPromises();
    expect(wrapper.text()).toContain("You're offline");
    window.dispatchEvent(new Event("online"));
    await flushPromises();
    expect(wrapper.text()).not.toContain("You're offline");
    wrapper.unmount();
  });
});
