import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import CategoriesPage from "../../src/pages/CategoriesPage.vue";
import HouseholdsPage from "../../src/pages/HouseholdsPage.vue";
import ReceiptsPage from "../../src/pages/ReceiptsPage.vue";
import SettingsPage from "../../src/pages/SettingsPage.vue";

describe("page headings", () => {
  it.each([
    ["categories", CategoriesPage, "/categories"],
    ["households", HouseholdsPage, "/households"],
    ["receipts", ReceiptsPage, "/receipts?scope=me&period=month&date=2026-11-15"],
    ["settings", SettingsPage, "/settings"],
  ])("gives the %s page exactly one heading", async (_name, component, path) => {
    const router = createRouter({ history: createMemoryHistory(), routes });
    router.push(path);
    await router.isReady();
    const wrapper = mount(component, { global: { plugins: [router, i18n] } });
    await settled();
    const headings = wrapper.findAll("h1");
    expect(headings).toHaveLength(1);
    expect(headings[0].text()).not.toBe("");
  });
});
