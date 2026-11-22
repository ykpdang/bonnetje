// @vitest-environment node
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";
import { compile } from "tailwindcss";
import { PALETTE_SIZE, SPECIAL_KEYS } from "../../src/lib/colors";

const require = createRequire(import.meta.url);
const ENTRY = resolve(__dirname, "../../src/theme/main.css");

/**
 * Compile the app stylesheet the way the Tailwind Vite plugin does, but with
 * no class names found in the source. Tailwind drops theme variables that
 * nothing uses, so a variable that survives this build is in every build.
 */
async function buildCss(): Promise<string> {
  const compiler = await compile(await readFile(ENTRY, "utf8"), {
    base: dirname(ENTRY),
    async loadStylesheet(id, base) {
      const path = id === "tailwindcss" ? require.resolve("tailwindcss/index.css") : resolve(base, id);
      return { path, base: dirname(path), content: await readFile(path, "utf8") };
    },
  });
  return compiler.build([]);
}

/** Variables read from JavaScript at runtime, which no class name refers to. */
const RUNTIME_VARS = [
  ...Array.from({ length: PALETTE_SIZE }, (_, i) => `--color-cat-${i}`),
  ...SPECIAL_KEYS.map((k) => `--color-cat-${k}`),
  "--color-fg",
  "--color-muted",
  "--color-line",
  "--color-raised",
  "--color-accent",
  "--color-warn",
  "--font-sans",
];

describe("built stylesheet", () => {
  it("defines every variable that charts read at runtime, in light mode too", async () => {
    const css = await buildCss();
    // The light values are in the theme layer; dark mode only overrides some of them.
    const theme = css.match(/@layer theme \{([\s\S]*?)\n\}/)?.[1] ?? "";
    expect(theme).not.toBe("");
    for (const name of RUNTIME_VARS) {
      expect(theme, name).toMatch(new RegExp(`${name}\\s*:`));
    }
  });
});
