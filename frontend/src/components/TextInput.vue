<script setup lang="ts">
import { ref } from "vue";

/**
 * A styled text field. `multiline` makes it a textarea. Other attributes, such
 * as name, type, required or aria-label, go to the field itself.
 */
defineProps<{ multiline?: boolean }>();
const model = defineModel<string>({ default: "" });

const field = ref<HTMLInputElement | HTMLTextAreaElement | null>(null);

defineExpose({
  focus: () => field.value?.focus(),
  select: () => field.value?.select(),
});
</script>

<template>
  <textarea
    v-if="multiline"
    ref="field"
    v-model="model"
    class="min-w-0 rounded-base border border-edge bg-raised px-md py-[7px] text-base text-fg placeholder:text-muted hover:border-muted md:text-[15px]"
  />
  <input
    v-else
    ref="field"
    v-model="model"
    class="min-w-0 rounded-base border border-edge bg-raised px-md py-[7px] text-base text-fg placeholder:text-muted hover:border-muted md:text-[15px]"
  />
</template>
