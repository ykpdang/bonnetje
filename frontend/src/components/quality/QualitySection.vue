<script setup lang="ts">
/**
 * A card on the data quality page that opens and closes, with its count in
 * the title. It starts open when it has something to show; without items it
 * shows the empty text instead of its content.
 */
defineProps<{ title: string; count: number; help: string; empty: string }>();
</script>

<template>
  <details class="card group min-w-0" :open="count > 0">
    <summary
      class="flex cursor-pointer list-none items-center gap-sm p-lg md:px-[20px] md:py-[18px] [&::-webkit-details-marker]:hidden"
    >
      <span class="text-muted transition-transform group-open:rotate-90" aria-hidden="true">▸</span>
      <h2 class="min-w-0 flex-1 break-words text-[16px] font-bold">{{ title }}</h2>
      <span
        data-test="section-count"
        class="shrink-0 rounded-full px-sm text-[13px] font-semibold tabular-nums"
        :class="count > 0 ? 'bg-accent-soft text-accent-strong' : 'bg-surface text-muted'"
      >{{ count }}</span>
    </summary>
    <div class="px-lg pb-lg md:px-[20px] md:pb-[18px]">
      <p class="mb-md text-[13px] text-muted">{{ help }}</p>
      <p v-if="count === 0" data-test="section-empty" class="text-muted">{{ empty }}</p>
      <slot v-else />
    </div>
  </details>
</template>
