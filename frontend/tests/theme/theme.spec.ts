import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import VChart from "vue-echarts";
import EChart from "../../src/components/EChart.vue";
import ThemePanel from "../../src/components/settings/ThemePanel.vue";
import { i18n } from "../../src/i18n";
import { THEME_KEY, applyTheme, setTheme, storedTheme, theme } from "../../src/theme/theme";

// Stubbed per mount rather than with vi.mock: the module registry is shared by
// the spec files of a worker, so EChart may already be bound to the real chart.
const FakeChart = { name: "FakeChart", props: ["theme", "option"], render: () => null };

const root = document.documentElement;

function addMetas() {
  document.head.insertAdjacentHTML(
    "beforeend",
    '<meta name="theme-color" content="#f6f6f4" media="(prefers-color-scheme: light)">' +
      '<meta name="theme-color" content="#161412" media="(prefers-color-scheme: dark)">',
  );
}
const colors = () =>
  [...document.querySelectorAll("meta[name=theme-color]")].map((m) => m.getAttribute("content"));

beforeEach(() => {
  localStorage.clear();
  addMetas();
});

afterEach(() => {
  vi.restoreAllMocks();
  applyTheme("system");
  document.querySelectorAll("meta[name=theme-color]").forEach((m) => m.remove());
  localStorage.clear();
});

describe("theme", () => {
  it("sets data-theme for light and dark and removes it for system", () => {
    setTheme("dark");
    expect(root.getAttribute("data-theme")).toBe("dark");
    setTheme("light");
    expect(root.getAttribute("data-theme")).toBe("light");
    setTheme("system");
    expect(root.hasAttribute("data-theme")).toBe(false);
  });

  it("remembers the choice in this browser", () => {
    setTheme("dark");
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(storedTheme()).toBe("dark");
    setTheme("system");
    expect(storedTheme()).toBe("system");
  });

  it("ignores a stored value that is not a theme", () => {
    localStorage.setItem(THEME_KEY, "purple");
    expect(storedTheme()).toBe("system");
  });

  it("works when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(storedTheme()).toBe("system");
    expect(() => setTheme("dark")).not.toThrow();
    expect(root.getAttribute("data-theme")).toBe("dark");
    expect(theme.value).toBe("dark");
  });

  it("makes the browser theme color follow the choice", () => {
    setTheme("dark");
    expect(colors()).toEqual(["#161412", "#161412"]);
    setTheme("light");
    expect(colors()).toEqual(["#f6f6f4", "#f6f6f4"]);
    setTheme("system");
    expect(colors()).toEqual(["#f6f6f4", "#161412"]);
  });

  it("is chosen with the buttons in Settings", async () => {
    const wrapper = mount(ThemePanel, { global: { plugins: [i18n] } });
    await wrapper.get('[data-test="theme-dark"]').trigger("click");
    expect(root.getAttribute("data-theme")).toBe("dark");
    expect(wrapper.get('[data-test="theme-dark"]').attributes("aria-pressed")).toBe("true");
    expect(wrapper.get('[data-test="theme-system"]').attributes("aria-pressed")).toBe("false");
    await wrapper.get('[data-test="theme-system"]').trigger("click");
    expect(root.hasAttribute("data-theme")).toBe(false);
  });

  it("makes charts read the colors again", async () => {
    const wrapper = mount(EChart, {
      props: { option: {}, height: "100px" },
      global: { stubs: { [VChart.name as string]: FakeChart } },
    });
    const before = wrapper.getComponent({ name: "FakeChart" }).props("theme");
    setTheme("dark");
    await flushPromises();
    const after = wrapper.getComponent({ name: "FakeChart" }).props("theme");
    expect(after).not.toBe(before);
  });
});

describe("tokens.css", () => {
  const css = readFileSync("src/theme/tokens.css", "utf8");
  const names = (block: string) => new Set([...block.matchAll(/(--color-[\w-]+):/g)].map((m) => m[1]));

  it("has a dark theme and a light theme next to the system rule", () => {
    expect(css).toContain(':root:not([data-theme="light"])');
    expect(css).toContain(':root[data-theme="dark"]');
    expect(css).toContain(':root[data-theme="light"]');
  });

  it("switches the same tokens by system and by choice", () => {
    const media = css.slice(css.indexOf("@media"), css.indexOf(':root[data-theme="dark"]'));
    const chosen = css.slice(css.indexOf(':root[data-theme="dark"]'), css.indexOf(':root[data-theme="light"]'));
    expect(names(chosen).size).toBeGreaterThan(30);
    expect(names(chosen)).toEqual(names(media));
  });
});
