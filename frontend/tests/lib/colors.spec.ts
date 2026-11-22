import { describe, expect, it } from "vitest";
import { categoryColors, groupColor, PALETTE_SIZE, pickerColor, SPECIAL_KEYS } from "../../src/lib/colors";
import { CATEGORY_PALETTE, OLDER_PALETTE } from "../../src/theme/palette";

const ah = (id: number) => ({ key: `ah:${id}`, color: null });

describe("categoryColors", () => {
  it("gives up to 16 AH categories 16 different colors, in id order", () => {
    const groups = Array.from({ length: PALETTE_SIZE }, (_, i) => ah(100 - i));
    const colorOf = categoryColors(groups);
    const colors = groups.map((g) => colorOf(g.key));
    expect(new Set(colors).size).toBe(PALETTE_SIZE);
    expect(colorOf("ah:85")).toBe("var(--color-cat-0)");
    expect(colorOf("ah:100")).toBe("var(--color-cat-15)");
  });

  it("does not depend on the order the categories come in", () => {
    const groups = [ah(3), ah(1), ah(2)];
    const a = categoryColors(groups);
    const b = categoryColors([...groups].reverse());
    for (const g of groups) expect(a(g.key)).toBe(b(g.key));
  });

  it("keeps the prominent categories apart when there are more categories than colors", () => {
    const groups = Array.from({ length: 20 }, (_, i) => ah(i + 1));
    // ah:1 and ah:17 share a slot by id order.
    expect(categoryColors(groups)("ah:1")).toBe(categoryColors(groups)("ah:17"));
    const prominent = ["ah:17", "ah:1", "ah:2", "ah:18", "ah:5"];
    const colorOf = categoryColors(groups, prominent);
    expect(new Set(prominent.map(colorOf)).size).toBe(prominent.length);
  });

  it("keeps the chosen color of an own group and avoids it for prominent AH categories", () => {
    const group = { key: "group:g", color: CATEGORY_PALETTE[0] };
    const colorOf = categoryColors([group, ah(1)], ["group:g", "ah:1"]);
    expect(colorOf("group:g")).toBe("var(--color-cat-0)");
    expect(colorOf("ah:1")).not.toBe("var(--color-cat-0)");
  });

  it("shows a group color of the older set in the slot at the same position", () => {
    const group = { key: "group:g", color: OLDER_PALETTE[3].toUpperCase() };
    const colorOf = categoryColors([group, ah(1), ah(2), ah(3), ah(4)], ["group:g", "ah:4"]);
    expect(colorOf("group:g")).toBe("var(--color-cat-3)");
    expect(colorOf("ah:4")).not.toBe("var(--color-cat-3)");
  });

  it("keeps a group color outside the palette as it is", () => {
    const colorOf = categoryColors([{ key: "group:g", color: "#123456" }]);
    expect(colorOf("group:g")).toBe("#123456");
  });

  it("gives the special buckets fixed neutral tones", () => {
    const colorOf = categoryColors([ah(1), { key: "unknown", color: null }]);
    for (const key of SPECIAL_KEYS) expect(colorOf(key)).toBe(`var(--color-cat-${key})`);
    expect(new Set(SPECIAL_KEYS.map(colorOf)).size).toBe(SPECIAL_KEYS.length);
  });

  it("gives the same answer every time", () => {
    const colorOf = categoryColors([ah(1), ah(2)]);
    expect(colorOf("ah:2")).toBe(colorOf("ah:2"));
  });
});

describe("group colors", () => {
  it("draws a palette color as its token and prefers the palette over the older set", () => {
    expect(groupColor(CATEGORY_PALETTE[5])).toBe("var(--color-cat-5)");
    // Pink is in both sets; it stays pink.
    const pink = OLDER_PALETTE.find((c) => CATEGORY_PALETTE.includes(c))!;
    expect(groupColor(pink)).toBe(`var(--color-cat-${CATEGORY_PALETTE.indexOf(pink)})`);
  });

  it("picks the palette color of the same slot in a color picker", () => {
    expect(pickerColor(OLDER_PALETTE[0])).toBe(CATEGORY_PALETTE[0]);
    expect(pickerColor("#123456")).toBe("#123456");
  });
});
