import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { i18n, initialLanguage, LANGUAGE_KEY, setLanguage } from "../../src/i18n";
import LanguagePanel from "../../src/components/settings/LanguagePanel.vue";

const browserLanguages = (languages: string[]) => {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages);
  vi.spyOn(navigator, "language", "get").mockReturnValue(languages[0] ?? "");
};

afterEach(() => {
  document.body.innerHTML = "";
});

describe("initialLanguage", () => {
  it("is Dutch for a Dutch browser", () => {
    browserLanguages(["nl-BE", "en"]);
    expect(initialLanguage()).toBe("nl");
  });

  it("is English for any other browser", () => {
    browserLanguages(["de-DE", "nl-NL"]);
    expect(initialLanguage()).toBe("en");
    browserLanguages([]);
    expect(initialLanguage()).toBe("en");
  });

  it("prefers the language chosen in this browser", () => {
    browserLanguages(["nl-NL"]);
    localStorage.setItem(LANGUAGE_KEY, "en");
    expect(initialLanguage()).toBe("en");
  });

  it("ignores a stored value that is not a language", () => {
    browserLanguages(["nl-NL"]);
    localStorage.setItem(LANGUAGE_KEY, "xx");
    expect(initialLanguage()).toBe("nl");
  });

  it("follows the browser when storage is blocked", () => {
    browserLanguages(["nl-NL"]);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(initialLanguage()).toBe("nl");
  });
});

describe("setLanguage", () => {
  it("switches the messages, remembers the choice and sets the page language", async () => {
    setLanguage("nl");
    await nextTick();
    expect(i18n.global.t("nav.settings")).toBe("Instellingen");
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("nl");
    expect(document.documentElement.lang).toBe("nl");
  });

  it("still switches when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    setLanguage("nl");
    expect(i18n.global.locale.value).toBe("nl");
  });
});

describe("LanguagePanel", () => {
  it("switches between English and Dutch", async () => {
    const wrapper = mount(LanguagePanel, { global: { plugins: [i18n] } });
    expect(wrapper.text()).toContain("Language / Taal");
    expect(wrapper.get('[data-test="language-en"]').attributes("aria-pressed")).toBe("true");

    await wrapper.get('[data-test="language-nl"]').trigger("click");
    expect(i18n.global.locale.value).toBe("nl");
    expect(wrapper.get('[data-test="language-nl"]').attributes("aria-pressed")).toBe("true");
    expect(wrapper.get('[data-test="language-en"]').attributes("aria-pressed")).toBe("false");
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("nl");

    await wrapper.get('[data-test="language-en"]').trigger("click");
    expect(i18n.global.locale.value).toBe("en");
    wrapper.unmount();
  });
});
