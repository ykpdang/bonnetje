<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";

/**
 * A Nutri-Score grade as a small letter tile, with its name for screen readers.
 *
 * The fills follow the score's green-to-red order. They are theme tokens, with
 * a letter color that stays readable on them in both themes.
 */
const props = defineProps<{ grade: string }>();

const GRADES = new Set(["A", "B", "C", "D", "E"]);

const { t } = useI18n();
const letter = computed(() => props.grade.toUpperCase());
</script>

<template>
  <span
    class="inline-flex size-5 shrink-0 items-center justify-center rounded-[4px] text-[12px] font-bold text-on-nutri"
    :style="{ backgroundColor: `var(--color-nutri-${GRADES.has(letter) ? letter.toLowerCase() : 'unknown'})` }"
    :title="t('savings.nutriScore', { grade: letter })"
    data-test="nutri-score"
  >
    <span aria-hidden="true">{{ letter }}</span>
    <span class="sr-only">{{ t("savings.nutriScore", { grade: letter }) }}</span>
  </span>
</template>
