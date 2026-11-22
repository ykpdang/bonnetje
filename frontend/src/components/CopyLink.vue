<script setup lang="ts">
import { ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import AppButton from "./AppButton.vue";

/** A read-only link with a Copy button, for single-use links an admin hands on. */
const props = defineProps<{ url: string; label: string }>();

const { t } = useI18n();
const id = useId();
const state = ref<"idle" | "copied" | "failed">("idle");

async function copy() {
  try {
    await navigator.clipboard.writeText(props.url);
    state.value = "copied";
  } catch {
    state.value = "failed";
  }
}

const selectAll = (event: Event) => (event.target as HTMLInputElement).select();
</script>

<template>
  <div class="flex flex-col gap-xs">
    <label :for="id" class="text-[13px] font-medium">{{ label }}</label>
    <div class="flex gap-sm">
      <input
        :id="id"
        :value="url"
        readonly
        data-test="copy-link-url"
        class="field min-w-0 flex-1 font-mono text-[13px]"
        @focus="selectAll"
      />
      <AppButton data-test="copy-link" @click="copy">{{ t("form.copy") }}</AppButton>
    </div>
    <p role="status" class="min-h-[1.25rem] text-[13px]" :class="state === 'failed' ? 'text-danger' : 'text-muted'">
      <template v-if="state === 'copied'">{{ t("form.copied") }}</template>
      <template v-else-if="state === 'failed'">{{ t("form.copyFailed") }}</template>
    </p>
  </div>
</template>
