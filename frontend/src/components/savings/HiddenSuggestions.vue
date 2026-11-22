<script setup lang="ts">
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { HiddenSuggestion } from "../../api/types";
import AppButton from "../AppButton.vue";
import AppDialog from "../AppDialog.vue";

/**
 * A link to the suggestions the user hid, which opens a list where each can be
 * shown again. Nothing shows while there are none.
 */
const props = defineProps<{ items: HiddenSuggestion[]; busy?: boolean }>();
const emit = defineEmits<{ show: [item: HiddenSuggestion] }>();

const { t } = useI18n();
const open = ref(false);
// The dialog closes by itself once the last suggestion is shown again.
watch(
  () => props.items.length,
  (n) => {
    if (n === 0) open.value = false;
  },
);
</script>

<template>
  <template v-if="items.length > 0 || open">
    <button
      type="button"
      class="text-[13px] text-muted underline hover:text-accent"
      data-test="hidden-link"
      @click="open = true"
    >
      {{ t("savings.hiddenLink", { n: items.length }) }}
    </button>
    <AppDialog
      v-model:open="open"
      :title="t('savings.hiddenTitle')"
      :description="t('savings.hiddenDescription')"
      :cancel-label="t('savings.close')"
    >
      <ul class="flex flex-col gap-sm" data-test="hidden-list">
        <li
          v-for="item in items"
          :key="`${item.webshop_id}-${item.alternative_webshop_id}`"
          class="flex items-center gap-md"
          data-test="hidden-item"
        >
          <span class="min-w-0 flex-1">
            <span class="block truncate font-medium">{{ item.alternative_title ?? t("savings.unknownProduct") }}</span>
            <span class="block truncate text-[13px] text-muted">
              {{ t("savings.hiddenFor", { title: item.title ?? t("savings.unknownProduct") }) }}
            </span>
          </span>
          <AppButton :disabled="busy" data-test="show-again" @click="emit('show', item)">
            {{ t("savings.showAgain") }}
          </AppButton>
        </li>
      </ul>
    </AppDialog>
  </template>
</template>
