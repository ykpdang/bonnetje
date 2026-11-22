<script setup lang="ts">
import { computed } from "vue";
import { RouterLink, type RouteLocationRaw } from "vue-router";

/**
 * A button. With `to` it is a router link and with `href` a plain link, both
 * styled the same way.
 */
const props = withDefaults(
  defineProps<{
    variant?: "primary" | "secondary" | "danger";
    type?: "button" | "submit";
    to?: RouteLocationRaw;
    href?: string;
  }>(),
  { variant: "secondary", type: "button", to: undefined, href: undefined },
);

const VARIANTS = {
  primary: "border-accent bg-accent text-on-accent hover:brightness-90",
  secondary: "border-line bg-raised text-fg shadow-[var(--shadow-card)] hover:border-edge hover:bg-surface",
  danger: "border-danger bg-danger text-on-accent hover:brightness-90",
} as const;

/** The element and the attributes it needs. */
const target = computed(() => {
  if (props.to !== undefined) return { tag: RouterLink, attrs: { to: props.to } };
  if (props.href !== undefined) return { tag: "a", attrs: { href: props.href } };
  return { tag: "button", attrs: { type: props.type } };
});
</script>

<template>
  <component
    :is="target.tag"
    v-bind="target.attrs"
    class="inline-block rounded-base border px-md py-[7px] text-center font-medium disabled:cursor-not-allowed disabled:opacity-50"
    :class="VARIANTS[variant]"
  >
    <slot />
  </component>
</template>
