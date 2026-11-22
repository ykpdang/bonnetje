import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { i18n } from "../../src/i18n";
import ScopeSwitcher from "../../src/components/ScopeSwitcher.vue";
import { useScopeNotice } from "../../src/composables/useScope";

describe("ScopeSwitcher", () => {
  it("lists Me and the households", async () => {
    server.use(
      http.get("/api/me", () =>
        HttpResponse.json({
          id: "u",
          email: null,
          display_name: "Dana",
          households: [
            { id: "h1", name: "Thuis", role: "owner" },
            { id: "h2", name: "Studenthuis", role: "member" },
          ],
        }),
      ),
    );
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { render: () => null } }],
    });
    router.push("/");
    await router.isReady();
    const wrapper = mount(ScopeSwitcher, { global: { plugins: [router, i18n] } });
    await settled();
    const options = wrapper.findAll("option").map((o) => o.text());
    expect(options).toEqual(["Me", "Thuis", "Studenthuis"]);
    // The value is the API scope, so pages pass it on unchanged.
    const values = wrapper.findAll("option").map((o) => o.attributes("value"));
    expect(values).toEqual(["me", "household:h1", "household:h2"]);
  });

  it("falls back to Me for a household the user is not in", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { render: () => null } }],
    });
    router.push("/?scope=household:left&period=week");
    await router.isReady();
    const wrapper = mount(ScopeSwitcher, { global: { plugins: [router, i18n] } });
    await settled();
    expect(router.currentRoute.value.query).toMatchObject({ scope: "me", period: "week" });
    expect((wrapper.find("select").element as HTMLSelectElement).value).toBe("me");
    expect(useScopeNotice().scopeWasReset.value).toBe(true);
  });
});
