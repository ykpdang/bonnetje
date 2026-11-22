<script setup lang="ts">
import type { RouteLocationRaw } from "vue-router";

/**
 * A card with a title, optional actions (such as small tab switches) on the
 * right of the title, and an optional link to more at the bottom.
 */
defineProps<{ title?: string; moreTo?: RouteLocationRaw; moreLabel?: string }>();
</script>

<template>
  <section class="card flex min-w-0 flex-col p-lg md:px-[20px] md:py-[18px]">
    <header v-if="title || $slots.actions" class="mb-md flex flex-wrap items-baseline justify-between gap-x-md gap-y-xs">
      <h2 v-if="title" class="min-w-0 truncate text-[16px] font-bold" :title="title">{{ title }}</h2>
      <div v-if="$slots.actions" class="ml-auto flex shrink-0 items-center gap-sm">
        <slot name="actions" />
      </div>
    </header>
    <slot />
    <RouterLink
      v-if="moreTo && moreLabel"
      :to="moreTo"
      class="mt-auto self-center pt-md text-[13px] font-semibold text-accent hover:underline"
    >
      {{ moreLabel }} <span aria-hidden="true">→</span>
    </RouterLink>
  </section>
</template>
