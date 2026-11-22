<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getHabits } from "../api/endpoints";
import { useAsync } from "../composables/useAsync";
import { habitHeadline } from "../lib/habits";

/**
 * The one shopping habit most worth acting on, in a line, with a link to all
 * habits. Hidden when there is none.
 */
const props = defineProps<{ scope: string; date: string; moreTo: RouteLocationRaw }>();

const { t } = useI18n();

const habits = useAsync(() => getHabits(props.scope, props.date), [() => props.scope, () => props.date], "finished");
const text = computed(() => (habits.data.value ? habitHeadline(habits.data.value, t) : null));
</script>

<template>
  <p v-if="text" data-test="habits-line" class="card flex flex-wrap items-baseline gap-x-md gap-y-xs px-lg py-md">
    <span class="min-w-0 flex-1">{{ text }}</span>
    <RouterLink :to="moreTo" class="shrink-0 text-[13px] font-semibold text-accent hover:underline">
      {{ t("habits.line.more") }} <span aria-hidden="true">→</span>
    </RouterLink>
  </p>
</template>
