<script setup lang="ts">
import { computed } from "vue";
import type { RouteLocationRaw } from "vue-router";
import type { ChangeDirection } from "../lib/format";
import ChangeBadge from "./ChangeBadge.vue";

const props = defineProps<{
  label: string;
  sublabel?: string;
  value: string;
  change?: { text: string; dir: ChangeDirection };
  /** Fraction 0..1 drawn as a bar behind the label. */
  share?: number;
  /** A data color (for example a category color) for the dot before the label. */
  color?: string;
  /** "bad" fills the bar in a warning tone, for example for a budget that is exceeded. */
  tone?: "bad";
  to?: RouteLocationRaw;
  /** Make the row a button that emits `select`. */
  button?: boolean;
}>();

const emit = defineEmits<{ select: [] }>();

const barWidth = computed(() => `${Math.round(Math.min(1, Math.max(0, props.share ?? 0)) * 100)}%`);
const hasBar = computed(() => props.share !== undefined);

/** A link, a button or plain content; the inside holds only inline elements, as a button needs. */
const target = computed(() => {
  if (props.to !== undefined) return { tag: "RouterLink", attrs: { to: props.to } };
  if (props.button) return { tag: "button", attrs: { type: "button", onClick: () => emit("select") } };
  return { tag: "div", attrs: {} };
});
</script>

<template>
  <div :class="hasBar ? 'py-[3px]' : 'border-b border-line py-sm last:border-b-0'">
    <component
      :is="target.tag"
      v-bind="target.attrs"
      class="group flex w-full min-w-0 items-center gap-md text-left"
      :class="{ 'rounded-[4px]': hasBar }"
    >
      <span
        class="relative flex min-w-0 flex-1 items-center gap-sm"
        :class="hasBar ? 'min-h-[32px] px-[10px] py-xs' : ''"
      >
        <span
          v-if="hasBar"
          class="absolute inset-y-0 left-0 rounded-[4px]"
          :class="tone === 'bad' ? 'bg-bar-bad' : 'bg-bar'"
          :style="{ width: barWidth }"
        />
        <span
          v-if="color"
          class="relative size-2.5 shrink-0 rounded-full"
          :style="{ backgroundColor: color }"
          aria-hidden="true"
        />
        <span class="relative min-w-0 flex-1">
          <span
            class="block truncate"
            :class="{ 'group-hover:text-accent group-hover:underline': target.tag !== 'div' }"
            :title="label"
          >{{ label }}</span>
          <span v-if="sublabel" class="block truncate text-[13px] text-muted" :title="sublabel">
            {{ sublabel }}
          </span>
          <!-- Extra inline content under the labels, such as tags. -->
          <span v-if="$slots.default" class="mt-xs flex flex-wrap gap-xs empty:hidden"><slot /></span>
        </span>
      </span>
      <ChangeBadge v-if="change" :change="change" />
      <span v-if="value" class="min-w-[4.5rem] shrink-0 text-right font-semibold tabular-nums">{{ value }}</span>
    </component>
  </div>
</template>
