<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import AppShell from "./components/AppShell.vue";
import AuthLayout from "./components/AuthLayout.vue";
import Banner from "./components/Banner.vue";
import { useOfflineNotice } from "./composables/useOnline";
import { useScopeNotice } from "./composables/useScope";

const { t } = useI18n();
const offlineNotice = useOfflineNotice();
const route = useRoute();
const router = useRouter();
const { scopeWasReset, dismiss } = useScopeNotice();

// Nothing renders before the first route is known: the shell asks the API for
// the user, which on a login page would send the browser to log in again.
const ready = ref(false);
router.isReady().then(
  () => (ready.value = true),
  () => (ready.value = true),
);
/** Login and account pages show without the navigation. */
const bare = computed(() => route.meta.public === true);

// The notice about a replaced scope belongs to the page where it happened.
watch(() => route.path, dismiss);
</script>

<template>
  <template v-if="ready">
    <AuthLayout v-if="bare">
      <Banner v-if="offlineNotice" tone="warning" class="mb-lg">{{ offlineNotice }}</Banner>
      <RouterView />
    </AuthLayout>
    <AppShell v-else>
      <Banner v-if="offlineNotice" tone="warning" class="mb-lg">{{ offlineNotice }}</Banner>
      <Banner v-if="scopeWasReset" tone="info" class="mb-lg" data-test="scope-reset">
        {{ t("scope.reset") }}
      </Banner>
      <RouterView />
    </AppShell>
  </template>
</template>
