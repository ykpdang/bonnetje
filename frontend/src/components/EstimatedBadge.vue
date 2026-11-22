<script setup lang="ts">
import { useI18n } from "vue-i18n";

/** A small label marking a category that is estimated from a similar product. */
defineProps<{ from?: string | null }>();

const { t } = useI18n();
</script>

<template>
  <span
    data-test="estimated-badge"
    class="inline-block shrink-0 rounded-full border border-dashed border-edge px-sm text-[12px] font-medium text-muted"
    :title="from ? t('estimate.from', { title: from }) : t('estimate.badgeTitle')"
  >{{ t("estimate.badge") }}</span>
</template>
