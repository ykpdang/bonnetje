<script setup lang="ts">
/** The small uppercase labels above a list of bar rows: what the rows are, and what the numbers are. */
defineProps<{ left: string; right: string }>();
</script>

<template>
  <div class="caps flex justify-between gap-md pb-[6px] text-muted">
    <span class="min-w-0 truncate">{{ left }}</span>
    <span class="shrink-0">{{ right }}</span>
  </div>
</template>
