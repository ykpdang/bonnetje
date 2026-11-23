import { watch } from "vue";
import {
  createRouter,
  createWebHistory,
  type RouteLocationNormalizedLoaded,
  type Router,
  type RouteRecordRaw,
} from "vue-router";
import { i18n } from "./i18n";

declare module "vue-router" {
  interface RouteMeta {
    /** The i18n key of the page name, shown in the document title. */
    title?: string;
    /** A login or account page that works without a session and shows without the navigation. */
    public?: boolean;
  }
}

export const routes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "overview",
    component: () => import("./pages/OverviewPage.vue"),
    meta: { title: "routes.overview" },
  },
  {
    path: "/insights",
    name: "insights",
    component: () => import("./pages/InsightsPage.vue"),
    meta: { title: "routes.insights" },
  },
  {
    path: "/products",
    name: "products",
    component: () => import("./pages/ProductsPage.vue"),
    meta: { title: "routes.products" },
  },
  {
    path: "/products/savings",
    name: "savings",
    component: () => import("./pages/SavingsPage.vue"),
    meta: { title: "routes.savings" },
  },
  {
    path: "/products/bonus",
    name: "bonus",
    component: () => import("./pages/BonusPage.vue"),
    meta: { title: "routes.bonus" },
  },
  {
    path: "/products/:webshopId",
    name: "product",
    component: () => import("./pages/ProductPage.vue"),
    meta: { title: "routes.product" },
  },
  {
    path: "/receipts",
    name: "receipts",
    component: () => import("./pages/ReceiptsPage.vue"),
    meta: { title: "routes.receipts" },
  },
  {
    path: "/receipts/:id",
    name: "receipt",
    component: () => import("./pages/ReceiptPage.vue"),
    meta: { title: "routes.receipt" },
  },
  {
    path: "/categories",
    name: "categories",
    component: () => import("./pages/CategoriesPage.vue"),
    meta: { title: "routes.categories" },
  },
  {
    path: "/households",
    name: "households",
    component: () => import("./pages/HouseholdsPage.vue"),
    meta: { title: "routes.households" },
  },
  {
    // The token is optional: the page takes it out of the address bar once it has read it.
    path: "/invite/:token?",
    name: "invite",
    component: () => import("./pages/InvitePage.vue"),
    meta: { title: "routes.invite" },
  },
  {
    path: "/settings",
    name: "settings",
    component: () => import("./pages/SettingsPage.vue"),
    meta: { title: "routes.settings" },
  },
  {
    path: "/data",
    name: "data",
    component: () => import("./pages/DataQualityPage.vue"),
    meta: { title: "routes.data" },
  },
  {
    path: "/year",
    name: "year",
    component: () => import("./pages/YearPage.vue"),
    meta: { title: "routes.year" },
  },
  {
    path: "/admin",
    name: "admin",
    component: () => import("./pages/AdminPage.vue"),
    meta: { title: "routes.admin" },
  },
  // ---- pages that work without a session ----
  {
    path: "/login",
    name: "login",
    component: () => import("./pages/auth/LoginPage.vue"),
    meta: { title: "routes.login", public: true },
  },
  {
    path: "/setup",
    name: "setup",
    component: () => import("./pages/auth/SetupPage.vue"),
    meta: { title: "routes.setup", public: true },
  },
  {
    path: "/register/:token?",
    name: "register",
    component: () => import("./pages/auth/RegisterPage.vue"),
    meta: { title: "routes.register", public: true },
  },
  {
    path: "/reset-password/:token",
    name: "reset-password",
    component: () => import("./pages/auth/ResetPasswordPage.vue"),
    meta: { title: "routes.resetPassword", public: true },
  },
  // Last: any other address shows a page that says so.
  {
    path: "/:pathMatch(.*)*",
    name: "not-found",
    component: () => import("./pages/NotFoundPage.vue"),
    meta: { title: "routes.notFound" },
  },
];

/** Name the current page in the document title, for example "Receipts · Bonnetje". */
export function setTitles(router: Router) {
  const apply = (to: RouteLocationNormalizedLoaded) => {
    const app = i18n.global.t("app.name");
    document.title = to.meta.title ? `${i18n.global.t(to.meta.title)} · ${app}` : app;
  };
  router.afterEach(apply);
  watch(i18n.global.locale, () => apply(router.currentRoute.value));
}

/** Messages browsers give when a lazily loaded file is missing. */
const CHUNK_ERROR =
  /dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS/i;
const RELOAD_KEY = "bonnetje:chunk-reload";

function storedTarget(): string | null {
  try {
    return sessionStorage.getItem(RELOAD_KEY);
  } catch {
    return null;
  }
}

function storeTarget(path: string | null) {
  try {
    if (path === null) sessionStorage.removeItem(RELOAD_KEY);
    else sessionStorage.setItem(RELOAD_KEY, path);
  } catch {
    // Without storage the guard against reload loops is off; a page that
    // still fails after one reload then shows the error instead.
  }
}

/**
 * Reload the page when a page's code fails to load, which happens when a new
 * version was deployed while the app was open.
 *
 * The reload happens once per address: if the same address fails again right
 * after, the error stays. Any successful navigation resets this.
 *
 * :param reload: Loads the app at a route's path; by default under the base path.
 */
export function reloadOnChunkError(
  router: Router,
  reload: (path: string) => void = (path) => window.location.assign(import.meta.env.BASE_URL + path.slice(1)),
) {
  router.onError((error: unknown, to) => {
    if (!(error instanceof Error) || !CHUNK_ERROR.test(error.message)) return;
    if (storedTarget() === to.fullPath) return;
    storeTarget(to.fullPath);
    reload(to.fullPath);
  });
  router.afterEach((_to, _from, failure) => {
    if (!failure) storeTarget(null);
  });
}

/** In the demo the visitor is always logged in, so the login and account pages lead to the overview. */
export function skipLoginInDemo(router: Router) {
  router.beforeEach((to) => (import.meta.env.VITE_DEMO === "1" && to.meta.public ? { name: "overview" } : true));
}

export const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  // A link to a section of a page, such as /products/bonus#offers, scrolls to it.
  scrollBehavior: (to) => (to.hash ? { el: to.hash } : false),
});
setTitles(router);
reloadOnChunkError(router);
skipLoginInDemo(router);
