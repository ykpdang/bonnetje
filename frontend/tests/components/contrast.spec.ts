import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { PALETTE_SIZE } from "../../src/lib/colors";
import { CATEGORY_PALETTE } from "../../src/theme/palette";

const css = readFileSync("src/theme/tokens.css", "utf8");
// Light-mode values live in the @theme block, before the dark media query.
const [lightCss, darkCss] = css.split("@media");

function parse(block: string): Map<string, string> {
  const vars = new Map<string, string>();
  for (const m of block.matchAll(/(--[\w-]+):\s*([^;]+);/g)) vars.set(m[1], m[2].trim());
  return vars;
}

const light = parse(lightCss);
// Dark mode redefines some tokens; the rest keep their light value.
const dark = new Map([...light, ...parse(darkCss)]);

function resolve(vars: Map<string, string>, name: string): string {
  let value = vars.get(name);
  if (!value) throw new Error(`missing token ${name}`);
  const ref = value.match(/^var\((--[\w-]+)\)$/);
  if (ref) value = resolve(vars, ref[1]);
  return value;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const BACKGROUNDS = ["--color-surface", "--color-raised"];
const MODES = [
  ["light", light],
  ["dark", dark],
] as const;

describe("text contrast", () => {
  for (const [mode, vars] of MODES) {
    for (const text of ["--color-down", "--color-up", "--color-muted", "--color-warn", "--color-accent", "--color-danger"]) {
      for (const bg of BACKGROUNDS) {
        it(`${mode}: ${text} on ${bg} is at least 4.5:1`, () => {
          expect(contrast(resolve(vars, text), resolve(vars, bg))).toBeGreaterThanOrEqual(4.5);
        });
      }
    }
  }
});

describe("muted text on a bar", () => {
  for (const [mode, vars] of MODES) {
    for (const bar of ["--color-bar", "--color-bar-bad"]) {
      it(`${mode}: --color-muted on ${bar} is at least 4.5:1`, () => {
        expect(contrast(resolve(vars, "--color-muted"), resolve(vars, bar))).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});

describe("Nutri-Score tiles", () => {
  for (const [mode, vars] of MODES) {
    for (const grade of ["a", "b", "c", "d", "e", "unknown"]) {
      it(`${mode}: the letter on --color-nutri-${grade} is at least 4.5:1`, () => {
        expect(contrast(resolve(vars, "--color-on-nutri"), resolve(vars, `--color-nutri-${grade}`))).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});

describe("category palette", () => {
  for (const [mode, vars] of MODES) {
    it(`${mode}: every color stands out from the background at 3:1`, () => {
      for (let i = 0; i < PALETTE_SIZE; i++) {
        for (const bg of BACKGROUNDS) {
          const ratio = contrast(resolve(vars, `--color-cat-${i}`), resolve(vars, bg));
          expect(ratio, `--color-cat-${i} on ${bg}`).toBeGreaterThanOrEqual(3);
        }
      }
    });
  }

  it("mirrors the light palette in palette.ts", () => {
    expect(CATEGORY_PALETTE).toHaveLength(PALETTE_SIZE);
    CATEGORY_PALETTE.forEach((hex, i) => expect(resolve(light, `--color-cat-${i}`)).toBe(hex));
  });
});
