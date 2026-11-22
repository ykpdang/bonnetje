<script setup lang="ts">
/** A small inline label, such as a receipt's tag; "warn" marks a receipt excluded from statistics. */
defineProps<{ tone?: "warn" }>();
</script>

<template>
  <span
    class="inline-flex max-w-full items-center gap-xs truncate rounded-full border px-sm text-[12px] leading-[20px]"
    :class="tone === 'warn' ? 'border-transparent bg-warn-soft font-semibold text-warn' : 'border-line bg-raised text-fg'"
  >
    <slot />
  </span>
</template>
