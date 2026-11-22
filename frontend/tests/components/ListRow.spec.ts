import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import ListRow from "../../src/components/ListRow.vue";

describe("ListRow", () => {
  it("truncates a long label and keeps the full text in title", () => {
    const label = "Biologische halfvolle melk met extra lange naam voor de test".slice(0, 60);
    expect(label).toHaveLength(60);
    const wrapper = mount(ListRow, { props: { label, value: "€ 1,00" } });
    const el = wrapper.find(`[title="${label}"]`);
    expect(el.exists()).toBe(true);
    expect(el.classes()).toContain("truncate");
  });

  it("shows an arrow for an upward change, not only a color", () => {
    const wrapper = mount(ListRow, {
      props: { label: "Melk", value: "€ 1,00", change: { text: "+5%", dir: "up" } },
    });
    expect(wrapper.text()).toContain("▲");
    expect(wrapper.text()).toContain("+5%");
  });

  it("shows a downward arrow", () => {
    const wrapper = mount(ListRow, {
      props: { label: "Melk", value: "€ 1,00", change: { text: "-5%", dir: "down" } },
    });
    expect(wrapper.text()).toContain("▼");
  });
});
