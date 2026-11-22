import type { OverviewLayout, OverviewWidgetSetting } from "../api/types";

/**
 * The widgets the overview can show, and the layout a user picks from them.
 *
 * The server stores a user's layout as it was saved. Reading it here drops ids
 * that are not (or no longer) widgets, keeps the saved order, and adds widgets
 * the layout does not mention at the end, shown or hidden as their default says.
 */

export const LAYOUT_VERSION = 1;

/** The widgets, in their default order. A wide widget takes the whole row. */
export const WIDGETS = [
  { id: "excluded-note", visible: true, wide: true },
  { id: "summary", visible: true, wide: true },
  { id: "habits-line", visible: false, wide: true },
  { id: "categories", visible: true, wide: false },
  { id: "top-products", visible: true, wide: false },
  { id: "offers", visible: true, wide: false },
  { id: "findings", visible: true, wide: false },
  { id: "members", visible: true, wide: false },
  { id: "saved", visible: false, wide: false },
  { id: "budget", visible: false, wide: false },
  { id: "inflation", visible: false, wide: false },
  { id: "deposits", visible: false, wide: false },
  { id: "year-review", visible: false, wide: false },
  { id: "heatmap", visible: false, wide: true },
] as const;

export type WidgetId = (typeof WIDGETS)[number]["id"];

export interface WidgetSetting {
  id: WidgetId;
  visible: boolean;
}

const KNOWN = new Map<string, (typeof WIDGETS)[number]>(WIDGETS.map((w) => [w.id, w]));

/** Whether a widget takes the whole row. */
export const isWide = (id: WidgetId) => KNOWN.get(id)?.wide ?? false;

/** The layout of a user who saved none. */
export function defaultLayout(): WidgetSetting[] {
  return WIDGETS.map((w) => ({ id: w.id, visible: w.visible }));
}

/**
 * The layout to show for what the server returned.
 *
 * :return: every widget once: the saved ones in their order, then the rest with
 *   their default visibility; the default layout when nothing usable was saved.
 */
export function readLayout(saved: OverviewLayout | null | undefined): WidgetSetting[] {
  if (!saved || saved.version !== LAYOUT_VERSION || !Array.isArray(saved.widgets)) return defaultLayout();
  const out: WidgetSetting[] = [];
  const seen = new Set<string>();
  for (const w of saved.widgets as OverviewWidgetSetting[]) {
    if (!KNOWN.has(w.id) || seen.has(w.id)) continue;
    seen.add(w.id);
    out.push({ id: w.id as WidgetId, visible: w.visible === true });
  }
  for (const w of WIDGETS) if (!seen.has(w.id)) out.push({ id: w.id, visible: w.visible });
  return out;
}

/** The body to save a layout with. */
export function toSaved(layout: WidgetSetting[]): OverviewLayout {
  return { version: LAYOUT_VERSION, widgets: layout.map((w) => ({ id: w.id, visible: w.visible })) };
}

/** A copy of a layout with the widget at `index` moved by `by` places, kept within the list. */
export function moveWidget(layout: WidgetSetting[], index: number, by: number): WidgetSetting[] {
  const to = Math.min(layout.length - 1, Math.max(0, index + by));
  if (to === index || index < 0 || index >= layout.length) return layout;
  const out = [...layout];
  const [item] = out.splice(index, 1);
  out.splice(to, 0, item);
  return out;
}

/** Whether two layouts show the same widgets in the same order. */
export function sameLayout(a: WidgetSetting[], b: WidgetSetting[]): boolean {
  return a.length === b.length && a.every((w, i) => w.id === b[i].id && w.visible === b[i].visible);
}
