<script setup lang="ts">
import { computed } from "vue";
import type { ChangeDirection } from "../lib/format";

const props = defineProps<{ change: { text: string; dir: ChangeDirection } }>();

const ARROWS: Record<ChangeDirection, string> = { up: "▲", down: "▼", flat: "", none: "" };

/** The text, with an arrow in front unless the text already starts with one. */
const shown = computed(() => {
  const arrow = ARROWS[props.change.dir];
  return arrow && !props.change.text.startsWith(arrow)
    ? `${arrow} ${props.change.text}`
    : props.change.text;
});
</script>

<template>
  <span
    class="whitespace-nowrap text-[12px] font-semibold tabular-nums"
    :class="{
      'text-up': change.dir === 'up',
      'text-down': change.dir === 'down',
      'text-muted': change.dir === 'flat' || change.dir === 'none',
    }"
  >
    {{ shown }}
  </span>
</template>
