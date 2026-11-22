<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";

/** Switch between the product list, the money-saving ideas and the bonus savings, keeping the household. */
const { t } = useI18n();
const route = useRoute();

const tabs = [
  { path: "/products", key: "all" },
  { path: "/products/savings", key: "savings" },
  { path: "/products/bonus", key: "bonus" },
] as const;

const scopeQuery = () => (route.query.scope ? { scope: route.query.scope } : {});
</script>

<template>
  <nav :aria-label="t('savings.tabsLabel')" class="flex gap-lg border-b border-line">
    <RouterLink
      v-for="tab in tabs"
      :key="tab.key"
      :to="{ path: tab.path, query: scopeQuery() }"
      custom
      v-slot="{ href, navigate }"
    >
      <a
        :href="href"
        :aria-current="route.path === tab.path ? 'page' : undefined"
        :data-test="`tab-${tab.key}`"
        class="-mb-px border-b-2 pb-sm font-medium"
        :class="route.path === tab.path ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-fg'"
        @click="navigate"
      >
        {{ t(`savings.tabs.${tab.key}`) }}
      </a>
    </RouterLink>
  </nav>
</template>
