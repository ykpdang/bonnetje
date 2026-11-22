import { ref } from "vue";

/** The theme choices: follow the system, or force light or dark. */
export const THEMES = ["system", "light", "dark"] as const;

export type Theme = (typeof THEMES)[number];

/** Where the chosen theme is remembered, per browser. Also read by public/theme-init.js. */
export const THEME_KEY = "bonnetje:theme";

/** The surface color of tokens.css in each theme, used for the browser's theme-color. */
const SURFACE = { light: "#f6f6f4", dark: "#161412" } as const;

function isTheme(value: unknown): value is Theme {
  return typeof value === "string" && (THEMES as readonly string[]).includes(value);
}

/**
 * The theme chosen in this browser.
 *
 * :return: the stored theme, or "system" when none is stored or storage is unavailable.
 */
export function storedTheme(): Theme {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return isTheme(value) ? value : "system";
  } catch {
    return "system";
  }
}

/** The current theme. */
export const theme = ref<Theme>(storedTheme());

/** Bumped every time a theme is applied, so charts read the tokens again. */
export const themeEpoch = ref(0);

/** Follow the theme in the theme-color meta tags, which are for light and for dark by media query. */
function setThemeColor(chosen: Theme) {
  for (const meta of document.querySelectorAll("meta[name=theme-color]")) {
    const own = (meta.getAttribute("media") ?? "").includes("dark") ? "dark" : "light";
    meta.setAttribute("content", SURFACE[chosen === "system" ? own : chosen]);
  }
}

/** Show a theme: set or remove data-theme on the root element and follow it in theme-color. */
export function applyTheme(chosen: Theme) {
  const root = document.documentElement;
  if (chosen === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", chosen);
  setThemeColor(chosen);
  theme.value = chosen;
  themeEpoch.value++;
}

/** Switch the theme and remember it in this browser. */
export function setTheme(chosen: Theme) {
  applyTheme(chosen);
  try {
    if (chosen === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, chosen);
  } catch {
    // The choice then lasts until the page closes.
  }
}
