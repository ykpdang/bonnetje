<script setup lang="ts">
import { useI18n } from "vue-i18n";
import AppDialog from "./AppDialog.vue";

/** The list of keyboard shortcuts, opened with "?". */
const open = defineModel<boolean>("open", { required: true });
const { t } = useI18n();

const MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/i.test(navigator.platform);

/** The shortcuts: the keys of each way to do it, and what it does. */
const rows = [
  { keys: [[MAC ? "⌘" : "Ctrl", "K"], ["/"]], label: "shortcuts.search" },
  { keys: [["←"]], label: "shortcuts.previous" },
  { keys: [["→"]], label: "shortcuts.next" },
  { keys: [["T"]], label: "shortcuts.today" },
  { keys: [["?"]], label: "shortcuts.help" },
];
</script>

<template>
  <AppDialog
    v-model:open="open"
    :title="t('shortcuts.title')"
    :description="t('shortcuts.description')"
    :cancel-label="t('shortcuts.close')"
  >
    <dl class="flex flex-col gap-sm" data-test="shortcuts-list">
      <div v-for="row in rows" :key="row.label" class="flex items-center justify-between gap-lg">
        <dt class="text-muted">{{ t(row.label) }}</dt>
        <dd class="flex shrink-0 items-center gap-xs">
          <template v-for="(combo, i) in row.keys" :key="i">
            <span v-if="i > 0" class="text-[13px] text-muted">/</span>
            <span class="flex items-center gap-xs">
              <kbd
                v-for="key in combo"
                :key="key"
                class="min-w-[1.75rem] rounded-base border border-line bg-surface px-sm py-xs text-center text-[13px] font-medium"
              >{{ key }}</kbd>
            </span>
          </template>
        </dd>
      </div>
    </dl>
  </AppDialog>
</template>
