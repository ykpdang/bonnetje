import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import Panel from "../../src/components/Panel.vue";
import StatTile from "../../src/components/StatTile.vue";
import DataTable from "../../src/components/DataTable.vue";
import EmptyState from "../../src/components/EmptyState.vue";
import Banner from "../../src/components/Banner.vue";

describe("Panel", () => {
  it("renders title, actions and body", () => {
    const wrapper = mount(Panel, {
      props: { title: "Spend" },
      slots: { default: "<p>body</p>", actions: "<button>act</button>" },
    });
    expect(wrapper.find("h2").text()).toBe("Spend");
    expect(wrapper.text()).toContain("body");
    expect(wrapper.find("button").text()).toBe("act");
  });
});

describe("StatTile", () => {
  it("shows label, value, change arrow and sub", () => {
    const wrapper = mount(StatTile, {
      props: { label: "Total", value: "€ 10", change: { text: "-2%", dir: "down" }, sub: "vs last" },
    });
    expect(wrapper.text()).toContain("Total");
    expect(wrapper.text()).toContain("€ 10");
    expect(wrapper.text()).toContain("▼");
    expect(wrapper.text()).toContain("vs last");
  });

  it("lets a long label wrap instead of cutting it off", () => {
    const label = "vs same period last year";
    const wrapper = mount(StatTile, { props: { label, value: "€ 10", pressed: false } });
    const span = wrapper.find(".caps");
    expect(span.text()).toBe(label);
    expect(span.classes()).not.toContain("truncate");
  });
});

describe("DataTable", () => {
  it("renders columns and rows inside a scroll wrapper", () => {
    const wrapper = mount(DataTable, {
      props: {
        columns: [
          { key: "name", label: "Name" },
          { key: "amount", label: "Amount", align: "right" },
        ],
        rows: [{ name: "Melk", amount: "€ 1" }],
      },
    });
    expect(wrapper.classes()).toContain("overflow-x-auto");
    expect(wrapper.findAll("th").map((t) => t.text())).toEqual(["Name", "Amount"]);
    expect(wrapper.findAll("td").map((t) => t.text())).toEqual(["Melk", "€ 1"]);
  });
});

describe("EmptyState", () => {
  it("renders a link action when given", () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { render: () => null } }],
    });
    const wrapper = mount(EmptyState, {
      props: { title: "Nothing", body: "Add some", actionLabel: "Go", actionTo: "/" },
      global: { plugins: [router] },
    });
    expect(wrapper.text()).toContain("Nothing");
    expect(wrapper.find("a").text()).toBe("Go");
  });
});

describe("Banner", () => {
  it("uses alert role for warnings and status for info", () => {
    const wrapper = mount(Banner, { props: { tone: "warning" }, slots: { default: "careful" } });
    expect(wrapper.attributes("role")).toBe("alert");
    const info = mount(Banner, { props: { tone: "info" }, slots: { default: "fyi" } });
    expect(info.attributes("role")).toBe("status");
  });
});
