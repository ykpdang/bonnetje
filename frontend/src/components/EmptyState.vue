<script setup lang="ts">
import type { RouteLocationRaw } from "vue-router";
import AppButton from "./AppButton.vue";

defineProps<{
  title: string;
  body?: string;
  actionLabel?: string;
  actionTo?: RouteLocationRaw;
  /** Leave out the card, for a state shown inside another card. */
  bare?: boolean;
}>();
</script>

<template>
  <div
    class="flex flex-col items-center gap-sm px-lg text-center"
    :class="bare ? 'py-lg' : 'card py-[40px]'"
  >
    <h2 class="text-[16px] font-bold">{{ title }}</h2>
    <p v-if="body" class="max-w-prose text-muted">{{ body }}</p>
    <AppButton v-if="actionLabel && actionTo" :to="actionTo" variant="primary" class="mt-sm">
      {{ actionLabel }}
    </AppButton>
  </div>
</template>
