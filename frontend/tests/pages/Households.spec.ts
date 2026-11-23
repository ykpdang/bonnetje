import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { settled } from "../network";
import { server } from "../../src/mocks/node";
import { i18n } from "../../src/i18n";
import { routes } from "../../src/router";
import HouseholdsPage from "../../src/pages/HouseholdsPage.vue";
import InvitePage from "../../src/pages/InvitePage.vue";

let mounted: VueWrapper | null = null;

async function mountAt(component: object, path: string, routeList: RouteRecordRaw[] = routes) {
  const router = createRouter({ history: createMemoryHistory(), routes: routeList });
  router.push(path);
  await router.isReady();
  mounted = mount(component, {
    attachTo: document.body,
    global: { plugins: [router, i18n] },
  });
  await settled();
  return { wrapper: mounted, router };
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

/** Wait for dialogs, which render in a portal after a tick. */
const settle = async () => {
  await settled();
  await new Promise((r) => setTimeout(r, 0));
  await settled();
};

const card = (wrapper: VueWrapper, name: string, members?: number) =>
  wrapper
    .findAll('[data-test="household"]')
    .find(
      (c) =>
        c.find("h2").text() === name &&
        (members === undefined || c.findAll('[data-test="member"]').length === members),
    )!;

describe("HouseholdsPage", () => {
  it("lists the existing households with their members and roles", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    const thuis = card(wrapper, "Thuis");
    expect(thuis.findAll('[data-test="member"]').map((m) => m.text())).toEqual([
      expect.stringContaining("Anna"),
      expect.stringContaining("Ben"),
    ]);
  });

  it("creates a household with the current user as owner", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    await wrapper.find('input[name="household-name"]').setValue("Thuis");
    await wrapper.find('[data-test="create-household"]').trigger("submit");
    await settled();
    const created = card(wrapper, "Thuis", 1);
    expect(created).toBeTruthy();
    const member = created.find('[data-test="member"]');
    expect(member.text()).toContain("Anna");
    expect(member.text()).toContain("Owner");
  });

  it("shows an invite link with its expiry date", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    await card(wrapper, "Thuis").find('[data-test="invite"]').trigger("click");
    await settled();
    const link = wrapper.find<HTMLInputElement>('[data-test="invite-url"]');
    expect(link.element.value).toContain("/invite/");
    expect(wrapper.find('[data-test="invite-expiry"]').text()).toMatch(/\d{4}/);
    expect(wrapper.find('[data-test="copy-invite"]').exists()).toBe(true);
  });

  it("explains last_owner when the last owner leaves", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    await card(wrapper, "Thuis").find('[data-test="leave"]').trigger("click");
    await settle();
    document.body.querySelector<HTMLElement>('[data-test="confirm-leave"]')!.click();
    await settle();
    expect(wrapper.find('[data-test="last-owner"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="last-owner"]').text()).toContain("someone else");
  });

  it("makes another member owner", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    const ben = card(wrapper, "Thuis")
      .findAll('[data-test="member"]')
      .find((m) => m.text().includes("Ben"))!;
    await ben.find('[data-test="make-owner"]').trigger("click");
    await settled();
    const after = card(wrapper, "Thuis")
      .findAll('[data-test="member"]')
      .find((m) => m.text().includes("Ben"))!;
    expect(after.text()).toContain("Owner");
  });

  it("deletes a household after confirming", async () => {
    const { wrapper } = await mountAt(HouseholdsPage, "/households");
    await card(wrapper, "Thuis").find('[data-test="delete-household"]').trigger("click");
    await settle();
    document.body.querySelector<HTMLElement>('[data-test="confirm-delete"]')!.click();
    await settle();
    expect(wrapper.findAll('[data-test="household"]')).toHaveLength(0);
  });
});

describe("InvitePage", () => {
  const household = {
    id: "11111111-1111-1111-1111-111111111111",
    name: "Thuis",
    members: [],
  };

  const preview = { household_name: "Thuis", inviter_name: "Bea" };

  /** Answer the preview, and record every accept request. */
  function serveInvite(token: string) {
    const accepts: unknown[] = [];
    server.use(
      http.get(`/api/invites/${token}`, () => HttpResponse.json(preview)),
      http.post(`/api/invites/${token}/accept`, async ({ request }) => {
        accepts.push(await request.json());
        return HttpResponse.json(household);
      }),
    );
    return accepts;
  }

  it("shows the household and inviter and does not join on its own", async () => {
    const accepts = serveInvite("goodtoken");
    const { wrapper, router } = await mountAt(InvitePage, "/invite/goodtoken");
    await settle();
    expect(wrapper.find('[data-test="invite-question"]').text()).toMatch(/Bea.*Thuis/);
    expect(wrapper.find('[data-test="join"]').text()).toBe("Join household");
    expect(accepts).toEqual([]);
    expect(router.currentRoute.value.name).toBe("invite");
  });

  it("joins after the button is pressed and goes to the household scope", async () => {
    const accepts = serveInvite("goodtoken");
    // A stub overview, so the test does not load the real page and its charts.
    const stubbed = routes.map((r) =>
      r.name === "overview" ? ({ ...r, component: { render: () => null } } as RouteRecordRaw) : r,
    );
    const { wrapper, router } = await mountAt(InvitePage, "/invite/goodtoken", stubbed);
    await settle();
    await wrapper.find('[data-test="join"]').trigger("click");
    await settle();
    expect(accepts).toEqual([{ confirm: true }]);
    expect(router.currentRoute.value.path).toBe("/");
    expect(router.currentRoute.value.query.scope).toBe(`household:${household.id}`);
  });

  it("takes the token out of the address bar once the invite is shown", async () => {
    serveInvite("goodtoken");
    window.history.replaceState(null, "", "/invite/goodtoken");
    await mountAt(InvitePage, "/invite/goodtoken");
    await settle();
    expect(window.location.pathname).toBe("/invite");
  });

  it("keeps the base path when it takes the token out of the address bar", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    serveInvite("goodtoken");
    window.history.replaceState(null, "", "/bonnetje/invite/goodtoken");
    await mountAt(InvitePage, "/invite/goodtoken");
    await settle();
    expect(window.location.pathname).toBe("/bonnetje/invite");
  });

  it("escapes HTML in the household and inviter names", async () => {
    server.use(
      http.get("/api/invites/htmltoken", () =>
        HttpResponse.json({ household_name: "<img src=x onerror=alert(1)>", inviter_name: "<b>Eve</b>" }),
      ),
    );
    const { wrapper } = await mountAt(InvitePage, "/invite/htmltoken");
    await settle();
    expect(wrapper.find("img").exists()).toBe(false);
    expect(wrapper.find('[data-test="invite-question"]').text()).toContain("<img src=x onerror=alert(1)>");
  });

  it.each([404, 410])("says the link is invalid or expired on %i", async (status) => {
    server.use(
      http.get("/api/invites/badtoken", () =>
        HttpResponse.json({ detail: "invite_invalid", message: "gone" }, { status }),
      ),
    );
    const { wrapper } = await mountAt(InvitePage, "/invite/badtoken");
    await settle();
    expect(wrapper.text()).toContain("invalid or has expired");
    expect(wrapper.find('[data-test="join"]').exists()).toBe(false);
  });

  it("says the link is invalid when it was used before the button was pressed", async () => {
    server.use(
      http.get("/api/invites/usedtoken", () => HttpResponse.json(preview)),
      http.post("/api/invites/usedtoken/accept", () =>
        HttpResponse.json({ detail: "invite_invalid", message: "gone" }, { status: 410 }),
      ),
    );
    const { wrapper, router } = await mountAt(InvitePage, "/invite/usedtoken");
    await settle();
    await wrapper.find('[data-test="join"]').trigger("click");
    await settle();
    expect(wrapper.text()).toContain("invalid or has expired");
    expect(router.currentRoute.value.name).toBe("invite");
  });
});
