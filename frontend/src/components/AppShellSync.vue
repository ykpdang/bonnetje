<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ApiError } from "../api/client";
import { syncNow } from "../api/endpoints";
import type { AhAccount } from "../api/types";
import { adopt, refresh } from "../composables/useSyncWatch";
import { formatAgo, formatDateTime } from "../lib/format";

/**
 * The sync state in the header: a dot (green when the last sync went well),
 * when the last sync finished, and a Sync now button that shows the progress
 * while a sync is queued or running. It emits `failed` with whether starting a
 * sync just failed.
 */
const props = defineProps<{ account: AhAccount | null }>();
const emit = defineEmits<{ failed: [boolean] }>();

const { t } = useI18n();

/** How often "2h ago" is brought up to date; this only redraws, it fetches nothing. */
const TICK_MS = 60_000;
const now = ref(Date.now());
let ticker: ReturnType<typeof setInterval> | undefined;
onMounted(() => {
  ticker = setInterval(() => (now.value = Date.now()), TICK_MS);
});
onBeforeUnmount(() => clearInterval(ticker));

const busy = ref(false);
const sync = computed(() => props.account?.sync ?? null);
const syncing = computed(() => sync.value !== null && sync.value.state !== "idle");

const dotClass = computed(() => {
  const a = props.account;
  if (syncing.value) return "animate-pulse bg-accent";
  const healthy = a?.status === "ok" && !a.last_sync_error && a.last_sync_at !== null;
  return healthy ? "bg-down" : "bg-gray-400";
});

const syncedText = computed(() => {
  const at = props.account?.last_sync_at;
  return at ? t("shell.sync.synced", { ago: formatAgo(at, now.value) }) : t("shell.sync.never");
});

const syncedTitle = computed(() => {
  const at = props.account?.last_sync_at;
  return at ? formatDateTime(at) : undefined;
});

const buttonLabel = computed(() => {
  const s = sync.value;
  if (!s || s.state === "idle") return t("shell.sync.syncNow");
  if (s.state === "queued") return t("shell.sync.queued");
  if (s.total !== null) return t("shell.sync.progress", { done: s.done, total: s.total });
  return s.done > 0 ? t("shell.sync.doneOnly", { done: s.done }) : t("shell.sync.running");
});

/** Start a sync. A not_linked answer means the account changed elsewhere, so it is reloaded. */
async function start() {
  busy.value = true;
  emit("failed", false);
  try {
    adopt(await syncNow());
  } catch (e) {
    emit("failed", true);
    if (e instanceof ApiError && e.detail === "not_linked") await refresh();
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div v-if="account" data-test="sync-status" class="flex min-w-0 items-center gap-sm text-[13px]">
    <span class="size-2 shrink-0 rounded-full" :class="dotClass" data-test="sync-dot" aria-hidden="true" />
    <RouterLink
      v-if="account.status === 'not_linked'"
      to="/settings#ah-account"
      data-test="sync-text"
      class="min-w-0 truncate text-muted hover:text-fg hover:underline"
    >
      {{ t("shell.sync.notLinked") }}
    </RouterLink>
    <span v-else data-test="sync-text" class="min-w-0 truncate text-muted" :title="syncedTitle">{{ syncedText }}</span>
    <button
      v-if="account.status === 'ok'"
      type="button"
      data-test="sync-now"
      class="shrink-0 whitespace-nowrap rounded-base border border-line bg-raised px-sm py-xs font-medium tabular-nums text-fg shadow-[var(--shadow-card)] hover:border-edge hover:bg-surface disabled:cursor-not-allowed disabled:opacity-60"
      :disabled="busy || syncing"
      @click="start"
    >
      <span aria-live="polite">{{ buttonLabel }}</span>
    </button>
  </div>
</template>
