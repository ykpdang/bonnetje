import { describe, expect, it } from "vitest";
import { defineComponent, h, ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import AppButton from "../../src/components/AppButton.vue";
import AppDialog from "../../src/components/AppDialog.vue";
import FormField from "../../src/components/FormField.vue";
import { i18n } from "../../src/i18n";
import TextInput from "../../src/components/TextInput.vue";

describe("FormField", () => {
  it("keeps the hint out of the label and points the input at it", () => {
    const wrapper = mount(FormField, {
      props: { label: "Username", hint: "Letters and digits" },
      slots: { default: `<template #default="{ hintId }"><input :aria-describedby="hintId" /></template>` },
      global: { plugins: [i18n] },
    });
    expect(wrapper.find("label").text()).toBe("Username");
    const hint = wrapper.find("span:not(label span)");
    expect(wrapper.find("label").text()).not.toContain("Letters");
    expect(wrapper.find("input").attributes("aria-describedby")).toBe(hint.attributes("id"));
    expect(hint.text()).toBe("Letters and digits");
  });
});

describe("AppButton", () => {
  it("is a plain button by default and a submit button on request", () => {
    expect(mount(AppButton).find("button").attributes("type")).toBe("button");
    expect(mount(AppButton, { props: { type: "submit" } }).find("button").attributes("type")).toBe("submit");
  });

  it("renders a link for href and a router link for to", async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/x", component: {} }] });
    expect(mount(AppButton, { props: { href: "https://example.org" } }).find("a").attributes("href")).toBe(
      "https://example.org",
    );
    const link = mount(AppButton, { props: { to: "/x" }, global: { plugins: [router] } });
    await flushPromises();
    expect(link.find("a").attributes("href")).toBe("/x");
  });
});

describe("TextInput", () => {
  it("binds its value and renders a textarea when multiline", async () => {
    const value = ref("a");
    const Host = defineComponent({
      setup: () => () =>
        h(TextInput, { modelValue: value.value, "onUpdate:modelValue": (v: string) => (value.value = v), name: "n" }),
    });
    const wrapper = mount(Host);
    await wrapper.find('input[name="n"]').setValue("b");
    expect(value.value).toBe("b");
    expect(mount(TextInput, { props: { multiline: true } }).find("textarea").exists()).toBe(true);
  });
});

describe("AppDialog", () => {
  it("shows title, description and actions and emits submit", async () => {
    let submitted = 0;
    const Host = defineComponent({
      setup: () => () =>
        h(
          AppDialog,
          { open: true, title: "Delete?", description: "It goes away.", cancelLabel: "Cancel", onSubmit: () => submitted++ },
          { actions: () => h(AppButton, { type: "submit", "data-test": "go" }, () => "Delete") },
        ),
    });
    mount(Host, { attachTo: document.body });
    await flushPromises();
    const dialog = document.body.querySelector('[role="dialog"]')!;
    expect(dialog.textContent).toContain("Delete?");
    expect(dialog.textContent).toContain("It goes away.");
    expect(dialog.textContent).toContain("Cancel");
    document.body.querySelector<HTMLElement>('[data-test="go"]')!.click();
    await flushPromises();
    expect(submitted).toBe(1);
  });
});
