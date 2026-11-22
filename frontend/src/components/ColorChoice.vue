<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { groupColor } from "../lib/colors";
import { GROUP_COLORS } from "../theme/palette";

/**
 * The color of an own group: one of the swatches, or a custom color from the
 * browser's color picker. A color that is no swatch shows as the custom one.
 */
const color = defineModel<string>({ required: true });
const props = defineProps<{ name: string }>();

const { t } = useI18n();
const custom = computed(() => !GROUP_COLORS.includes(color.value.toLowerCase()));
</script>

<template>
  <fieldset class="flex flex-wrap items-center gap-sm">
    <legend class="mb-xs text-[13px] text-muted">{{ t("categories.color") }}</legend>
    <label v-for="(swatch, i) in GROUP_COLORS" :key="swatch" class="cursor-pointer">
      <input
        v-model="color"
        type="radio"
        :name="props.name"
        :value="swatch"
        class="peer sr-only"
        :aria-label="t('categories.colorN', { n: i + 1 })"
      />
      <span
        class="block size-7 rounded-full border-[3px] border-raised outline outline-1 outline-line peer-checked:outline-2 peer-checked:outline-fg peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent"
        :style="{ backgroundColor: groupColor(swatch) }"
        aria-hidden="true"
      />
    </label>
    <!--
      The custom color: a ring of every hue around the color itself. Choosing a
      swatch leaves the picker's value, so going back to it is one click.
    -->
    <span
      class="relative block size-7 rounded-full p-[3px] outline-offset-2 focus-within:outline focus-within:outline-2 focus-within:outline-accent"
      :class="custom ? 'outline outline-2 outline-fg' : ''"
      style="background: conic-gradient(red, yellow, lime, cyan, blue, magenta, red)"
    >
      <span class="block size-full rounded-full border-2 border-raised" :style="{ backgroundColor: custom ? color : 'var(--color-raised)' }" aria-hidden="true" />
      <input
        type="color"
        :name="`${props.name}-custom`"
        :value="custom ? color : '#888888'"
        :aria-label="custom ? t('categories.customColorChosen') : t('categories.customColor')"
        :data-selected="custom ? 'true' : 'false'"
        class="absolute inset-0 size-full cursor-pointer opacity-0"
        @input="color = ($event.target as HTMLInputElement).value"
      />
    </span>
  </fieldset>
</template>
