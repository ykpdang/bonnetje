<script setup lang="ts">
import { nextTick, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { moveWidget, type WidgetSetting } from "../../lib/overviewLayout";
import AppButton from "../AppButton.vue";

/**
 * The list of the overview's widgets while the overview is being edited: a
 * checkbox shows or hides each, and buttons move it up or down. A screen reader
 * hears where a moved widget ended up.
 */
const layout = defineModel<WidgetSetting[]>({ required: true });
defineProps<{ saving: boolean; error: string | null; notice: string | null }>();
const emit = defineEmits<{ save: []; cancel: []; reset: [] }>();

const { t } = useI18n();

/** What the live region last said about a move. */
const moved = ref("");
const heading = ref<HTMLElement | null>(null);

// The button that opened the list is gone now; start from the list's heading.
onMounted(() => heading.value?.focus());

const nameOf = (w: WidgetSetting) => t(`overview.widgets.${w.id}`);
const buttonId = (w: WidgetSetting, direction: "up" | "down") => `widget-${w.id}-${direction}`;

function setVisible(index: number, visible: boolean) {
  layout.value = layout.value.map((w, i) => (i === index ? { ...w, visible } : w));
}

/** Move a widget and keep the focus on the button pressed, or on the other one once it reaches an end. */
async function move(index: number, by: number) {
  const next = moveWidget(layout.value, index, by);
  if (next === layout.value) return;
  layout.value = next;
  const to = index + by;
  const widget = next[to];
  moved.value = t("overview.edit.moved", { name: nameOf(widget), n: to + 1, total: next.length });
  await nextTick();
  const atEnd = by < 0 ? to === 0 : to === next.length - 1;
  const direction = (by < 0) !== atEnd ? "up" : "down";
  document.getElementById(buttonId(widget, direction))?.focus();
}
</script>

<template>
  <section data-test="overview-editor" class="card p-lg md:px-[20px] md:py-[18px]" aria-labelledby="overview-editor-title">
    <h2 id="overview-editor-title" ref="heading" tabindex="-1" class="text-[16px] font-bold outline-none">
      {{ t("overview.edit.title") }}
    </h2>
    <p class="mt-xs text-[13px] text-muted">{{ t("overview.edit.intro") }}</p>
    <ol :aria-label="t('overview.edit.list')" class="mt-md">
      <li
        v-for="(w, i) in layout"
        :key="w.id"
        data-test="editor-widget"
        :data-editor-widget="w.id"
        class="flex items-center gap-sm border-b border-line py-xs last:border-b-0"
      >
        <label class="flex min-w-0 flex-1 cursor-pointer items-center gap-sm py-xs">
          <input
            type="checkbox"
            class="size-[16px] shrink-0 accent-[var(--color-accent)]"
            :checked="w.visible"
            @change="setVisible(i, ($event.target as HTMLInputElement).checked)"
          />
          <span class="min-w-0 break-words">{{ nameOf(w) }}</span>
        </label>
        <button
          :id="buttonId(w, 'up')"
          type="button"
          data-test="move-up"
          class="min-h-[44px] min-w-[44px] rounded-base border border-line px-sm py-xs text-[13px] hover:border-edge disabled:opacity-40 md:min-h-0 md:min-w-0"
          :aria-label="t('overview.edit.up', { name: nameOf(w) })"
          :disabled="i === 0"
          @click="move(i, -1)"
        >
          <span aria-hidden="true">↑</span>
        </button>
        <button
          :id="buttonId(w, 'down')"
          type="button"
          data-test="move-down"
          class="min-h-[44px] min-w-[44px] rounded-base border border-line px-sm py-xs text-[13px] hover:border-edge disabled:opacity-40 md:min-h-0 md:min-w-0"
          :aria-label="t('overview.edit.down', { name: nameOf(w) })"
          :disabled="i === layout.length - 1"
          @click="move(i, 1)"
        >
          <span aria-hidden="true">↓</span>
        </button>
      </li>
    </ol>
    <p class="sr-only" role="status" aria-live="polite">{{ moved }}</p>
    <p v-if="error" data-test="editor-error" role="alert" class="mt-md text-[13px] text-down">{{ error }}</p>
    <p v-else data-test="editor-notice" role="status" class="mt-md text-[13px] text-muted empty:hidden">{{ notice }}</p>
    <div class="mt-md flex flex-wrap items-center gap-sm">
      <AppButton data-test="editor-save" variant="primary" :disabled="saving" @click="emit('save')">
        {{ saving ? t("overview.edit.saving") : t("overview.edit.save") }}
      </AppButton>
      <AppButton data-test="editor-cancel" variant="secondary" :disabled="saving" @click="emit('cancel')">
        {{ t("overview.edit.cancel") }}
      </AppButton>
      <AppButton data-test="editor-reset" class="ml-auto" :disabled="saving" @click="emit('reset')">
        {{ t("overview.edit.reset") }}
      </AppButton>
    </div>
  </section>
</template>
