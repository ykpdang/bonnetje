<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import type { AhAccount } from "../api/types";
import Banner from "./Banner.vue";

/**
 * A warning above every page when the AH login has expired or the last sync
 * failed. Settings shows the same in its AH account card, so it is left out
 * there; while a new sync runs, an old failure is not shown.
 */
const props = defineProps<{ account: AhAccount | null }>();

const { t } = useI18n();
const route = useRoute();

const problem = computed<"needs_relink" | "failed" | null>(() => {
  const a = props.account;
  if (!a || route.path === "/settings") return null;
  if (a.status === "needs_relink") return "needs_relink";
  if (a.status === "ok" && a.last_sync_error && a.sync.state === "idle") return "failed";
  return null;
});
</script>

<template>
  <Banner v-if="problem === 'needs_relink'" tone="warning" data-test="shell-relink" class="mb-lg">
    {{ t("shell.banner.needsRelink") }}
    <RouterLink to="/settings#ah-account">{{ t("shell.banner.relinkAction") }}</RouterLink>
  </Banner>
  <Banner v-else-if="problem === 'failed'" tone="warning" data-test="shell-failed" class="mb-lg">
    {{ t("shell.banner.failed", { reason: account?.last_sync_error ?? "" }) }}
    <RouterLink v-if="route.path !== '/data'" to="/data">{{ t("shell.banner.dataAction") }}</RouterLink>
  </Banner>
</template>
