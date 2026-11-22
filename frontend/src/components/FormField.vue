<script setup lang="ts">
import { useId } from "vue";
import { useI18n } from "vue-i18n";

/**
 * A labelled form field. The slot holds the input and receives `hintId`, to
 * point the input's aria-describedby at the hint under it.
 */
defineProps<{ label: string; hint?: string; optional?: boolean }>();

const { t } = useI18n();
const hintId = useId();
</script>

<template>
  <div class="flex flex-col gap-xs">
    <label class="flex flex-col gap-xs">
      <span class="text-[13px] font-medium">
        {{ label }}<span v-if="optional" class="font-normal text-muted"> {{ t("form.optional") }}</span>
      </span>
      <slot :hintId="hint ? hintId : undefined" />
    </label>
    <span v-if="hint" :id="hintId" class="text-[13px] text-muted">{{ hint }}</span>
  </div>
</template>
