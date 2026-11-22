import { watch } from "vue";
import { createI18n } from "vue-i18n";
import en from "./en.json";
import nl from "./nl.json";

/** The UI languages, each named in its own language for the language switch. */
export const LANGUAGES = { en: "English", nl: "Nederlands" } as const;

export type Language = keyof typeof LANGUAGES;

/** Where the chosen language is remembered, per browser. */
export const LANGUAGE_KEY = "bonnetje:language";

function isLanguage(value: unknown): value is Language {
  return typeof value === "string" && Object.hasOwn(LANGUAGES, value);
}

function storedLanguage(): Language | null {
  try {
    const value = localStorage.getItem(LANGUAGE_KEY);
    return isLanguage(value) ? value : null;
  } catch {
    return null;
  }
}

/**
 * The language to start in: the one chosen in this browser, else Dutch for a
 * Dutch browser, else English.
 *
 * :return: the language.
 */
export function initialLanguage(): Language {
  const stored = storedLanguage();
  if (stored) return stored;
  const browser = typeof navigator === "undefined" ? [] : (navigator.languages ?? [navigator.language]);
  const first = browser.find(Boolean) ?? "";
  return first.toLowerCase().startsWith("nl") ? "nl" : "en";
}

export const i18n = createI18n({
  legacy: false,
  locale: initialLanguage(),
  fallbackLocale: "en",
  messages: { en, nl },
});

/** Switch the UI language and remember it in this browser. */
export function setLanguage(language: Language) {
  i18n.global.locale.value = language;
  try {
    localStorage.setItem(LANGUAGE_KEY, language);
  } catch {
    // Without storage the choice lasts until the page is reloaded.
  }
}

// The page's lang attribute follows the UI language, for screen readers and hyphenation.
if (typeof document !== "undefined") {
  watch(
    i18n.global.locale,
    (language) => {
      document.documentElement.lang = language;
    },
    { immediate: true },
  );
}
