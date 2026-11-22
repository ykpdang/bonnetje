import { CATEGORY_PALETTE, OLDER_PALETTE } from "../theme/palette";

/** The number of category colors, `--color-cat-0` up to `--color-cat-15`. */
export const PALETTE_SIZE = 16;

/**
 * The palette slot of a stored group color: its place in the palette, else
 * its place in the older set of group colors.
 *
 * :return: the slot, or -1 for a color in neither.
 */
export function paletteSlot(color: string): number {
  const hex = color.toLowerCase();
  const slot = CATEGORY_PALETTE.indexOf(hex);
  return slot !== -1 ? slot : OLDER_PALETTE.indexOf(hex);
}

/**
 * The CSS color to draw a group with. A color with a palette slot becomes
 * `var(--color-cat-N)`, so it follows light and dark mode; any other color
 * is used as it is.
 */
export function groupColor(color: string): string {
  const slot = paletteSlot(color);
  return slot === -1 ? color : `var(--color-cat-${slot})`;
}

/** The palette value a color picker shows as chosen for a stored group color. */
export function pickerColor(color: string): string {
  const slot = paletteSlot(color);
  return slot === -1 ? color : CATEGORY_PALETTE[slot];
}

/** Buckets that are not categories. Each has a fixed neutral tone, `--color-cat-<key>`. */
export const SPECIAL_KEYS = ["unknown", "deposit", "stamps", "adjustment", "other"] as const;

/** A top-level bucket key with its own group color, or null. */
export interface Colored {
  key: string;
  color: string | null;
}

const slotColor = (slot: number) => `var(--color-cat-${slot})`;
const isSpecial = (key: string) => (SPECIAL_KEYS as readonly string[]).includes(key);

/** Order AH keys ("ah:<id>") by numeric id, others by text. */
function byId(a: string, b: string): number {
  const ia = Number(a.slice(a.indexOf(":") + 1));
  const ib = Number(b.slice(b.indexOf(":") + 1));
  return Number.isFinite(ia) && Number.isFinite(ib) && ia !== ib ? ia - ib : a.localeCompare(b);
}

/**
 * The colors of the top-level buckets of one view, so each keeps one color in
 * the chart, the list and the drill-down.
 *
 * Own groups keep their chosen color (see groupColor). Unknown, deposit, stamps, adjustment and
 * "other" get fixed neutral tones. AH categories take palette colors in order
 * of their id. With more AH categories than colors the colors repeat, but no
 * two keys in `prominent` (for example the series in the chart) share one.
 *
 * :return: a function from bucket key to CSS color. Keys outside the view get
 *   the "other" tone.
 */
export function categoryColors(buckets: Colored[], prominent: string[] = []): (key: string) => string {
  const ahKeys = new Set<string>();
  const stored = new Map<string, string>();
  for (const b of buckets) {
    if (isSpecial(b.key)) continue;
    if (b.color) stored.set(b.key, b.color);
    else ahKeys.add(b.key);
  }
  const slots = new Map([...ahKeys].sort(byId).map((key, i) => [key, i % PALETTE_SIZE]));

  // Prominent groups hold the palette color they chose; prominent AH categories
  // then move off any color already held.
  const held = new Set<number>();
  for (const key of prominent) {
    const color = stored.get(key);
    const slot = color === undefined ? -1 : paletteSlot(color);
    if (slot !== -1) held.add(slot);
  }
  for (const key of prominent) {
    const slot = slots.get(key);
    if (slot === undefined) continue;
    if (held.has(slot)) {
      const free = Array.from({ length: PALETTE_SIZE }, (_, i) => i).find((i) => !held.has(i));
      if (free === undefined) continue;
      slots.set(key, free);
      held.add(free);
    } else {
      held.add(slot);
    }
  }

  return (key) => {
    if (isSpecial(key)) return `var(--color-cat-${key})`;
    const color = stored.get(key);
    if (color) return groupColor(color);
    const slot = slots.get(key);
    return slot === undefined ? "var(--color-cat-other)" : slotColor(slot);
  };
}
