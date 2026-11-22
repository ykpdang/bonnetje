/**
 * The light-mode category palette, which is also the set of colors an own
 * group can take. Group colors are stored as these values.
 *
 * The same values appear as `--color-cat-N` in `tokens.css`; a test keeps the
 * two in sync.
 */
export const CATEGORY_PALETTE: readonly string[] = [
  "#c2410c",
  "#115e59",
  "#a16207",
  "#312e81",
  "#ea580c",
  "#0e7490",
  "#7c2d12",
  "#4d7c0f",
  "#9f1239",
  "#1d4ed8",
  "#db2777",
  "#6b21a8",
  "#b45309",
  "#15803d",
  "#a21caf",
  "#854d0e",
];

/**
 * The colors offered for an own group, in order of hue: the nine most distinct
 * of the category palette, in light and in dark mode. A group may also have any
 * other color, picked as a custom color.
 */
export const GROUP_COLORS: readonly string[] = [
  "#c2410c",
  "#a16207",
  "#4d7c0f",
  "#115e59",
  "#0e7490",
  "#1d4ed8",
  "#6b21a8",
  "#db2777",
  "#9f1239",
];

/**
 * Another set of colors a group may be stored with. Such a group shows in
 * the slot at the same position: the color at index N here shows as
 * `--color-cat-N`.
 */
export const OLDER_PALETTE: readonly string[] = [
  "#2563eb",
  "#d97706",
  "#059669",
  "#9333ea",
  "#db2777",
  "#0891b2",
  "#4d7c0f",
  "#dc2626",
  "#4f46e5",
  "#a16207",
  "#0d9488",
  "#c026d3",
  "#ea580c",
  "#0369a1",
  "#be123c",
  "#854d0e",
];
