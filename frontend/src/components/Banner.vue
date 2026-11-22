<script setup lang="ts">
defineProps<{ tone: "info" | "warning" }>();
</script>

<template>
  <div
    :role="tone === 'warning' ? 'alert' : 'status'"
    class="rounded-card px-lg py-md text-fg [&_a]:font-semibold [&_a]:underline"
    :class="tone === 'warning' ? 'border border-warn bg-warn-soft' : 'card'"
  >
    <slot />
  </div>
</template>
