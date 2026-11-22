<script setup lang="ts">
import { ref } from "vue";
import type { RouteLocationRaw } from "vue-router";
import { useI18n } from "vue-i18n";
import { logout } from "../api/endpoints";
import { forgetStoredAnswers } from "../api/storedAnswers";

/**
 * The rows of the personal menu: the pages that have no tab, then Log out.
 * The header's popover and the phone's Me sheet both show it.
 */
defineProps<{
  items: { key: string; to: RouteLocationRaw; current: boolean }[];
}>();

/** A page was chosen, also the one already open, so the menu can close. */
const emit = defineEmits<{ chosen: [] }>();

const { t } = useI18n();
const failed = ref(false);

async function logOut() {
  failed.value = false;
  try {
    const { redirect } = await logout();
    await forgetStoredAnswers();
    // Replace, so Back does not return to a page with the account's data.
    window.location.replace(redirect);
  } catch {
    failed.value = true;
  }
}
</script>

<template>
  <ul class="py-xs">
    <li v-for="item in items" :key="item.key">
      <RouterLink :to="item.to" custom v-slot="{ href, navigate }">
        <a
          :href="href"
          :aria-current="item.current ? 'page' : undefined"
          class="flex min-h-[44px] items-center px-lg font-medium hover:bg-surface"
          :class="item.current ? 'text-accent' : 'text-fg'"
          @click="
            navigate($event);
            emit('chosen');
          "
        >
          {{ t(`nav.${item.key}`) }}
        </a>
      </RouterLink>
    </li>
    <li class="mt-xs border-t border-line pt-xs">
      <button
        type="button"
        data-test="menu-logout"
        class="flex min-h-[44px] w-full items-center px-lg text-left font-medium text-fg hover:bg-surface"
        @click="logOut"
      >
        {{ t("nav.logout") }}
      </button>
      <p v-if="failed" data-test="logout-error" role="alert" class="px-lg pb-sm text-sm text-danger">
        {{ t("nav.logoutError") }}
      </p>
    </li>
  </ul>
</template>
