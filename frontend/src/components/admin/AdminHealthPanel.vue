<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { AdminHealth, AdminUser } from "../../api/types";
import { formatDateTime } from "../../lib/format";
import Panel from "../Panel.vue";

/** Unparsed AH data per format, sync counts and the latest failed syncs. */
const props = defineProps<{ health: AdminHealth; users: AdminUser[] }>();

const { t } = useI18n();

const counts = computed(() => [
  { key: "linked", value: props.health.sync.linked_accounts },
  { key: "needsRelink", value: props.health.sync.needs_relink },
  { key: "queued", value: props.health.sync.queued },
  { key: "running", value: props.health.sync.running },
  { key: "failed", value: props.health.sync.failed_last_week },
]);

const nameOf = (id: string) => props.users.find((u) => u.id === id)?.name ?? t("admin.health.unknownUser");
</script>

<template>
  <Panel :title="t('admin.health.title')">
    <div class="flex flex-col gap-lg">
      <section aria-labelledby="health-sync">
        <h3 id="health-sync" class="mb-sm font-semibold">{{ t("admin.health.syncTitle") }}</h3>
        <dl class="grid grid-cols-2 gap-sm sm:grid-cols-5" data-test="health-counts">
          <div v-for="c in counts" :key="c.key" class="rounded-base bg-surface px-md py-sm">
            <dt class="text-[13px] text-muted">{{ t(`admin.health.counts.${c.key}`) }}</dt>
            <dd class="text-[20px] font-bold tabular-nums">{{ c.value }}</dd>
          </div>
        </dl>
      </section>

      <section aria-labelledby="health-formats">
        <h3 id="health-formats" class="mb-sm font-semibold">{{ t("admin.health.formatsTitle") }}</h3>
        <p v-if="health.formats.length === 0" class="text-muted" data-test="health-formats-empty">
          {{ t("admin.health.formatsEmpty") }}
        </p>
        <div v-else class="overflow-x-auto">
          <table class="w-full min-w-[32rem] text-left text-[14px]" data-test="health-formats">
            <thead>
              <tr class="border-b border-line text-[13px] text-muted">
                <th scope="col" class="py-xs pr-md font-medium">{{ t("admin.health.kind") }}</th>
                <th scope="col" class="py-xs pr-md font-medium">{{ t("admin.health.format") }}</th>
                <th scope="col" class="py-xs pr-md text-right font-medium">{{ t("admin.health.open") }}</th>
                <th scope="col" class="py-xs pr-md font-medium">{{ t("admin.health.lastSeen") }}</th>
                <th scope="col" class="py-xs font-medium">{{ t("admin.health.lastError") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(f, i) in health.formats" :key="i" class="border-b border-line last:border-b-0">
                <td class="py-xs pr-md">{{ t(`admin.health.kinds.${f.kind}`) }}</td>
                <td class="py-xs pr-md font-mono text-[13px]">{{ f.ah_format ?? t("admin.health.unknownFormat") }}</td>
                <td class="py-xs pr-md text-right tabular-nums">{{ f.open }}</td>
                <td class="py-xs pr-md whitespace-nowrap">{{ formatDateTime(f.last_seen) }}</td>
                <td class="py-xs break-words">{{ f.last_error ?? "" }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="health-errors">
        <h3 id="health-errors" class="mb-sm font-semibold">{{ t("admin.health.errorsTitle") }}</h3>
        <p v-if="health.sync.recent_errors.length === 0" class="text-muted">{{ t("admin.health.errorsEmpty") }}</p>
        <ul v-else data-test="health-errors">
          <li v-for="(e, i) in health.sync.recent_errors" :key="i" class="border-b border-line py-sm last:border-b-0">
            <span class="font-medium">{{ nameOf(e.user_id) }}</span>
            <span v-if="e.at" class="text-[13px] text-muted"> · {{ formatDateTime(e.at) }}</span>
            <span class="block break-words text-[14px]">{{ e.error ?? t("admin.health.noMessage") }}</span>
          </li>
        </ul>
      </section>
    </div>
  </Panel>
</template>
