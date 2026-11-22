<script setup lang="ts">
import type { ChangeDirection } from "../lib/format";
import ChangeBadge from "./ChangeBadge.vue";

/**
 * One number in a strip of numbers: a small uppercase label, the value and
 * its change. With `pressed` set it is a toggle button that emits `select`,
 * underlined in the accent color while pressed.
 */
const props = defineProps<{
  label: string;
  value: string;
  change?: { text: string; dir: ChangeDirection };
  sub?: string;
  pressed?: boolean;
}>();

const emit = defineEmits<{ select: [] }>();
const isButton = () => props.pressed !== undefined;
</script>

<template>
  <component
    :is="isButton() ? 'button' : 'div'"
    v-bind="isButton() ? { type: 'button', 'aria-pressed': pressed } : {}"
    class="flex min-w-0 flex-col gap-xs border-b-2 px-lg pb-[14px] pt-lg text-left md:px-[20px]"
    :class="[
      pressed ? 'border-accent' : 'border-transparent',
      isButton() ? 'cursor-pointer hover:bg-surface' : '',
    ]"
    @click="isButton() && emit('select')"
  >
    <span class="caps min-h-[2.4em] leading-[1.2]" :class="pressed ? 'text-fg' : 'text-muted'">{{ label }}</span>
    <span class="flex flex-wrap items-baseline gap-x-sm">
      <span class="text-[22px] font-bold tabular-nums md:text-[24px]">{{ value }}</span>
      <ChangeBadge v-if="change" :change="change" />
    </span>
    <span v-if="sub" class="truncate text-[13px] text-muted" :title="sub">{{ sub }}</span>
  </component>
</template>
