import { describe, expect, it } from "vitest";
import type { OverviewLayout } from "../../src/api/types";
import { defaultLayout, moveWidget, readLayout, sameLayout, toSaved, WIDGETS } from "../../src/lib/overviewLayout";

const visibleIds = (layout: { id: string; visible: boolean }[]) => layout.filter((w) => w.visible).map((w) => w.id);

describe("overview layout", () => {
  it("shows a compact overview by default", () => {
    expect(visibleIds(defaultLayout())).toEqual([
      "excluded-note",
      "summary",
      "categories",
      "top-products",
      "offers",
      "findings",
      "members",
    ]);
    expect(defaultLayout()).toHaveLength(WIDGETS.length);
  });

  it("reads nothing saved, or another version, as the default", () => {
    expect(readLayout(null)).toEqual(defaultLayout());
    expect(readLayout({ version: 2, widgets: [] } as unknown as OverviewLayout)).toEqual(defaultLayout());
  });

  it("keeps the saved order, drops unknown and repeated ids, and adds new widgets with their default", () => {
    const layout = readLayout({
      version: 1,
      widgets: [
        { id: "heatmap", visible: true },
        { id: "gone-widget", visible: true },
        { id: "summary", visible: false },
        { id: "heatmap", visible: false },
      ],
    });
    expect(layout.slice(0, 2)).toEqual([
      { id: "heatmap", visible: true },
      { id: "summary", visible: false },
    ]);
    expect(layout).toHaveLength(WIDGETS.length);
    expect(layout.map((w) => w.id)).not.toContain("gone-widget");
    // The rest follow in their default order, shown as their default says.
    expect(layout[2]).toEqual({ id: "excluded-note", visible: true });
    expect(layout.find((w) => w.id === "budget")).toEqual({ id: "budget", visible: false });
  });

  it("moves a widget within the list only", () => {
    const layout = defaultLayout();
    const moved = moveWidget(layout, 1, -1);
    expect(moved.slice(0, 2).map((w) => w.id)).toEqual(["summary", "excluded-note"]);
    expect(moveWidget(layout, 0, -1)).toBe(layout);
    expect(moveWidget(layout, layout.length - 1, 1)).toBe(layout);
    expect(sameLayout(layout, defaultLayout())).toBe(true);
    expect(sameLayout(layout, moved)).toBe(false);
  });

  it("saves every widget with the version", () => {
    const saved = toSaved(defaultLayout());
    expect(saved.version).toBe(1);
    expect(saved.widgets).toHaveLength(WIDGETS.length);
    expect(saved.widgets[1]).toEqual({ id: "summary", visible: true });
  });
});
