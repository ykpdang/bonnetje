<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { exportUrl } from "../api/endpoints";

/** A link that downloads the receipt lines of a scope and date range as CSV. */
defineProps<{ scope: string; from: string; to: string }>();

const { t } = useI18n();
</script>

<template>
  <div class="text-center">
    <a :href="exportUrl(scope, from, to)" download class="text-[13px] font-semibold text-accent hover:underline">
      {{ t("export.csv") }}
    </a>
  </div>
</template>
