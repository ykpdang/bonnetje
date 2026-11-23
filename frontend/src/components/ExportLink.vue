<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { exportUrl } from "../api/endpoints";

/**
 * A link that downloads the receipt lines of a scope and date range as CSV.
 *
 * The demo has none: its data lives in the browser, and a download goes to the server.
 */
defineProps<{ scope: string; from: string; to: string }>();

const { t } = useI18n();
const demo = import.meta.env.VITE_DEMO === "1";
</script>

<template>
  <div v-if="!demo" class="text-center">
    <a :href="exportUrl(scope, from, to)" download class="text-[13px] font-semibold text-accent hover:underline">
      {{ t("export.csv") }}
    </a>
  </div>
</template>
