<script setup lang="ts">
import {
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
  DialogTrigger,
  PopoverContent,
  PopoverPortal,
  PopoverRoot,
  PopoverTrigger,
} from "reka-ui";
import { computed, ref, watch } from "vue";
import { useRoute, type LocationQuery, type RouteLocationRaw } from "vue-router";
import { useI18n } from "vue-i18n";
import { ApiError } from "../api/client";
import { syncNow } from "../api/endpoints";
import { useMe } from "../composables/useMe";
import { helpOpen, searchOpen, useGlobalShortcuts } from "../composables/useShortcuts";
import { adopt, refresh, useSyncWatch } from "../composables/useSyncWatch";
import AppShellBanner from "./AppShellBanner.vue";
import AppShellMenu from "./AppShellMenu.vue";
import AppShellSync from "./AppShellSync.vue";
import Banner from "./Banner.vue";
import SearchPalette from "./SearchPalette.vue";
import ShortcutsHelp from "./ShortcutsHelp.vue";

const { t } = useI18n();
const { me } = useMe();
const route = useRoute();
const { account } = useSyncWatch();
useGlobalShortcuts();
/** Whether pressing Sync now in the header just failed. */
const syncStartFailed = ref(false);

/** The query keys that pick the household and period, carried between Overview, Insights and Receipts. */
const VIEW_KEYS = ["scope", "period", "date", "from", "to"] as const;

interface NavItem {
  path: string;
  key: string;
  keeps: readonly string[];
}

/** The pages people look at often; each has a tab and a slot in the phone's bottom bar. */
const TABS: NavItem[] = [
  { path: "/", key: "overview", keeps: VIEW_KEYS },
  { path: "/insights", key: "insights", keeps: VIEW_KEYS },
  { path: "/receipts", key: "receipts", keeps: VIEW_KEYS },
  { path: "/products", key: "products", keeps: ["scope"] },
];

/** The pages people set up once; they are in the personal menu. */
const MENU_PAGES: NavItem[] = [
  { path: "/categories", key: "categories", keeps: [] },
  { path: "/households", key: "households", keeps: [] },
  { path: "/settings", key: "settings", keeps: [] },
];

/** The menu's pages, with Admin last for admins. */
const menuPages = computed<NavItem[]>(() =>
  me.value?.is_admin ? [...MENU_PAGES, { path: "/admin", key: "admin", keeps: [] }] : MENU_PAGES,
);
const menuRows = computed(() =>
  menuPages.value.map((item) => ({ key: item.key, to: linkTo(item), current: isCurrent(item.path) })),
);
/** Whether the current page is one in the menu. */
const menuCurrent = computed(() => menuRows.value.some((row) => row.current));
const accountOpen = ref(false);
const meOpen = ref(false);
// Going to a page closes the menus.
watch(
  () => route.fullPath,
  () => {
    accountOpen.value = false;
    meOpen.value = false;
  },
);

/**
 * The link target of an item. Overview, Insights and Receipts keep the chosen
 * household and period, Products only the household.
 */
function linkTo(item: NavItem): RouteLocationRaw {
  if (item.keeps.length === 0) return item.path;
  const query: LocationQuery = {};
  for (const key of item.keeps) {
    const value = route.query[key];
    if (value !== undefined) query[key] = value;
  }
  return { path: item.path, query };
}

/** Pages the search offers: the navigation, and the pages only reached from within. */
const searchPages = computed(() => {
  const extra: NavItem[] = [
    { path: "/products/savings", key: "savings", keeps: ["scope"] },
    { path: "/products/bonus", key: "bonus", keeps: ["scope"] },
    { path: "/data", key: "data", keeps: [] },
  ];
  const all = [...TABS, ...extra, ...menuPages.value];
  return all.map((item) => ({ key: item.key, label: t(`routes.${item.key}`), to: linkTo(item) }));
});

/** Start a sync from the search, and show the header's warning when that fails. */
async function startSync() {
  syncStartFailed.value = false;
  try {
    adopt(await syncNow());
  } catch (e) {
    syncStartFailed.value = true;
    if (e instanceof ApiError && e.detail === "not_linked") await refresh();
  }
}

/** The overview link is active only on "/"; others also match sub-routes. */
function isCurrent(path: string): boolean {
  const current = route.path;
  return path === "/" ? current === "/" : current === path || current.startsWith(`${path}/`);
}
</script>

<template>
  <div class="min-h-screen bg-surface text-fg">
    <!--
      One row from lg up: name, tabs, then sync state, search and the personal
      menu. Narrower, those three sit next to the name and the tabs (md only;
      phones use the bottom bar) take a row of their own below.
    -->
    <header class="border-b border-line">
      <div class="mx-auto flex max-w-[1100px] flex-wrap items-center gap-x-lg px-lg lg:flex-nowrap">
        <span class="py-md pr-sm text-[18px] font-bold">{{ t("app.name") }}</span>
        <div class="ml-auto flex min-w-0 items-center gap-md lg:order-last lg:ml-0">
          <AppShellSync :account="account" @failed="syncStartFailed = $event" />
          <button
            type="button"
            data-test="search-button"
            class="flex shrink-0 items-center gap-sm rounded-base border border-line bg-raised px-sm py-xs text-muted shadow-[var(--shadow-card)] hover:border-edge hover:text-fg"
            :aria-label="t('search.open')"
            :aria-keyshortcuts="'Control+K Meta+K /'"
            @click="searchOpen = true"
          >
            <svg class="size-[16px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <span class="hidden text-[13px] lg:inline" aria-hidden="true">{{ t("search.open") }}</span>
          </button>
          <PopoverRoot v-model:open="accountOpen">
            <PopoverTrigger
              data-test="account-button"
              :aria-current="menuCurrent ? 'page' : undefined"
              class="hidden min-w-0 items-center gap-xs rounded-base px-sm py-xs text-[13px] font-medium md:flex"
              :class="menuCurrent ? 'text-accent' : 'text-muted hover:text-fg'"
            >
              <span class="max-w-[16ch] truncate">{{ me?.display_name || t("nav.account") }}</span>
              <svg class="size-[14px] shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </PopoverTrigger>
            <PopoverPortal>
              <PopoverContent
                data-test="account-menu"
                align="end"
                :side-offset="4"
                class="z-50 min-w-[14rem] rounded-card bg-raised text-fg shadow-[var(--shadow-card),0_8px_24px_rgba(0,0,0,0.14)]"
              >
                <AppShellMenu :items="menuRows" @chosen="accountOpen = false" />
              </PopoverContent>
            </PopoverPortal>
          </PopoverRoot>
        </div>
        <nav
          :aria-label="t('nav.main')"
          data-test="top-bar"
          class="order-last hidden basis-full items-stretch gap-lg self-stretch md:flex lg:order-none lg:mr-auto lg:basis-auto lg:gap-xl"
        >
          <RouterLink
            v-for="item in TABS"
            :key="item.key"
            :to="linkTo(item)"
            custom
            v-slot="{ href, navigate }"
          >
            <a
              :href="href"
              :aria-current="isCurrent(item.path) ? 'page' : undefined"
              class="-mb-px flex items-center border-b-2 py-md font-medium"
              :class="isCurrent(item.path) ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-fg'"
              @click="navigate"
            >
              {{ t(`nav.${item.key}`) }}
            </a>
          </RouterLink>
        </nav>
      </div>
    </header>

    <main class="mx-auto max-w-[1100px] px-lg pb-[calc(6rem+env(safe-area-inset-bottom))] pt-xl md:pb-[56px] md:pt-[28px]">
      <Banner v-if="syncStartFailed" tone="warning" data-test="sync-start-error" class="mb-lg">
        {{ t("shell.sync.startError") }}
      </Banner>
      <AppShellBanner :account="account" />
      <slot />
    </main>

    <SearchPalette v-model:open="searchOpen" :pages="searchPages" @sync="startSync" />
    <ShortcutsHelp v-model:open="helpOpen" />

    <!--
      Five slots share the phone's width: the four tabs and "Me", which opens a
      sheet with the personal menu. The slot of "Me" is active on its pages.
    -->
    <nav
      :aria-label="t('nav.main')"
      data-test="bottom-bar"
      class="fixed inset-x-0 bottom-0 z-30 flex border-t border-line bg-raised pb-[env(safe-area-inset-bottom)] md:hidden"
    >
      <RouterLink
        v-for="item in TABS"
        :key="item.key"
        :to="linkTo(item)"
        custom
        v-slot="{ href, navigate }"
      >
        <a
          :href="href"
          :aria-current="isCurrent(item.path) ? 'page' : undefined"
          class="-mt-px min-w-0 flex-1 border-t-2 px-0.5 py-3 text-center text-xs font-medium"
          :class="isCurrent(item.path) ? 'border-accent text-accent' : 'border-transparent text-muted'"
          @click="navigate"
        >
          {{ t(`nav.short.${item.key}`) }}
        </a>
      </RouterLink>
      <DialogRoot v-model:open="meOpen">
        <DialogTrigger as-child>
          <button
            type="button"
            data-test="me-button"
            :aria-current="menuCurrent ? 'page' : undefined"
            class="-mt-px min-w-0 flex-1 border-t-2 px-0.5 py-3 text-center text-xs font-medium"
            :class="menuCurrent ? 'border-accent text-accent' : 'border-transparent text-muted'"
          >
            {{ t("nav.me") }}
          </button>
        </DialogTrigger>
        <DialogPortal>
          <DialogOverlay class="fixed inset-0 z-40 bg-black/40 md:hidden" />
          <DialogContent
            data-test="me-sheet"
            class="fixed inset-x-0 bottom-0 z-50 rounded-t-card bg-raised pb-[env(safe-area-inset-bottom)] text-fg shadow-[var(--shadow-card),0_-8px_24px_rgba(0,0,0,0.18)] md:hidden"
          >
            <DialogTitle class="caps px-lg pb-xs pt-lg text-muted">{{ t("nav.me") }}</DialogTitle>
            <DialogDescription class="sr-only">{{ t("nav.meHelp") }}</DialogDescription>
            <AppShellMenu :items="menuRows" class="pb-sm" @chosen="meOpen = false" />
          </DialogContent>
        </DialogPortal>
      </DialogRoot>
    </nav>
  </div>
</template>
