// @vitest-environment node
import { describe, expect, it } from "vitest";
import en from "../../src/i18n/en.json";
import nl from "../../src/i18n/nl.json";
import { i18n } from "../../src/i18n";

/**
 * Every translation must have exactly the messages of en.json, with the same
 * placeholders and the same number of plural forms. A change to en.json
 * fails here until the translations follow.
 */

type Messages = { [key: string]: string | Messages };

/** Every message, by its dotted key. */
function flatten(messages: Messages, prefix = ""): Map<string, string> {
  const out = new Map<string, string>();
  for (const [key, value] of Object.entries(messages)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") out.set(path, value);
    else for (const [k, v] of flatten(value, path)) out.set(k, v);
  }
  return out;
}

/** The placeholders of a message, for example ["n", "total"]. */
const placeholders = (message: string) => [...new Set(message.match(/\{\w+\}/g) ?? [])].sort();

/** The number of plural forms, which vue-i18n separates with "|". */
const pluralForms = (message: string) => message.split("|").length;

const english = flatten(en);

describe.each([["nl", flatten(nl)]])("%s.json", (language, translated) => {
  it("has every key of en.json", () => {
    const missing = [...english.keys()].filter((key) => !translated.has(key));
    expect(missing).toEqual([]);
  });

  it("has no keys that en.json lacks", () => {
    const extra = [...translated.keys()].filter((key) => !english.has(key));
    expect(extra).toEqual([]);
  });

  it("uses the same placeholders and plural forms", () => {
    const different = [...english]
      .filter(([key]) => translated.has(key))
      .filter(([key, message]) => {
        const other = translated.get(key)!;
        return (
          placeholders(other).join() !== placeholders(message).join() || pluralForms(other) !== pluralForms(message)
        );
      })
      .map(([key]) => key);
    expect(different).toEqual([]);
  });

  it("has no empty messages", () => {
    const empty = [...translated].filter(([, message]) => !message.trim()).map(([key]) => key);
    expect(empty).toEqual([]);
  });

  it("compiles every message and fills in its placeholders", () => {
    const t = i18n.global.t as (key: string, values: Record<string, unknown>, options: object) => string;
    const broken = [...translated.keys()].filter((key) => {
      const values = Object.fromEntries(placeholders(english.get(key)!).map((p) => [p.slice(1, -1), "X"]));
      const text = t(key, values, { locale: language, plural: 2 });
      return text === key || /[{}]/.test(text);
    });
    expect(broken).toEqual([]);
  });
});
