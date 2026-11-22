<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
  addNotificationTarget,
  deleteNotificationTarget,
  getNotifications,
  putNotificationSettings,
  testNotificationTarget,
} from "../../api/endpoints";
import type { Notifications, NotificationSettings, NotificationTarget } from "../../api/types";
import { useAsync } from "../../composables/useAsync";
import { errorText } from "../../lib/apiErrors";
import { formatDateTime } from "../../lib/format";
import AppButton from "../AppButton.vue";
import Banner from "../Banner.vue";
import FormField from "../FormField.vue";
import Panel from "../Panel.vue";
import TextInput from "../TextInput.vue";

/** How often the targets are fetched again while a test message waits to be sent. */
const TEST_POLL_MS = 3_000;
/** How many times to fetch before giving up on a test message: about a minute. */
const TEST_POLL_LIMIT = 20;
const APPRISE_WIKI = "https://github.com/caronc/apprise/wiki";
const EXAMPLES = [
  { url: "ntfy://my-topic", key: "ntfy" },
  { url: "ntfys://ntfy.example.com/my-topic", key: "ntfySelf" },
  { url: "tgram://bot-token/chat-id", key: "telegram" },
  { url: "discord://webhook-id/webhook-token", key: "discord" },
  { url: "mailtos://user:app-password@gmail.com", key: "mail" },
];
/** Kinds whose scheme names the service badly; the rest show the scheme. */
const KIND_NAMES: Record<string, string> = { tgram: "Telegram", discord: "Discord" };
const MAIL_KINDS = new Set(["mailto", "mailtos"]);

function kindName(kind: string): string {
  return MAIL_KINDS.has(kind) ? t("notifications.kindMail") : (KIND_NAMES[kind] ?? kind);
}

const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6];
const HOURS = Array.from({ length: 24 }, (_, h) => h);

const { t } = useI18n();

const loaded = useAsync(() => getNotifications());
const view = ref<Notifications | null>(null);
watch(loaded.data, (data) => {
  if (data) adopt(data);
});

/** The settings form; it follows the server until the user changes it. */
const form = ref<NotificationSettings | null>(null);
const dirty = ref(false);

/** Take over a newer state. The form follows unless it has unsaved changes. */
function adopt(next: Notifications) {
  view.value = next;
  if (!dirty.value) form.value = { ...next.settings };
  schedulePoll();
}

function edit<K extends keyof NotificationSettings>(key: K, value: NotificationSettings[K]) {
  if (!form.value) return;
  form.value = { ...form.value, [key]: value };
  dirty.value = true;
  savedSettings.value = false;
}

// ---- settings ----

const savingSettings = ref(false);
const savedSettings = ref(false);
const settingsError = ref<string | null>(null);

async function saveSettings() {
  if (!form.value) return;
  settingsError.value = null;
  savingSettings.value = true;
  try {
    const next = await putNotificationSettings(form.value);
    dirty.value = false;
    adopt(next);
    savedSettings.value = true;
  } catch (e) {
    settingsError.value = errorText(e);
  } finally {
    savingSettings.value = false;
  }
}

// ---- targets ----

const newUrl = ref("");
const adding = ref(false);
const targetError = ref<string | null>(null);

function replaceTarget(target: NotificationTarget) {
  if (!view.value) return;
  view.value = { ...view.value, targets: view.value.targets.map((x) => (x.id === target.id ? target : x)) };
}

async function addTarget() {
  const url = newUrl.value.trim();
  if (!url || !view.value) return;
  targetError.value = null;
  adding.value = true;
  try {
    const target = await addNotificationTarget(url);
    view.value = { ...view.value, targets: [...view.value.targets, target] };
    newUrl.value = "";
  } catch (e) {
    targetError.value = errorText(e);
  } finally {
    adding.value = false;
  }
}

async function removeTarget(target: NotificationTarget) {
  targetError.value = null;
  try {
    await deleteNotificationTarget(target.id);
    if (view.value) view.value = { ...view.value, targets: view.value.targets.filter((x) => x.id !== target.id) };
  } catch (e) {
    targetError.value = errorText(e);
  }
}

async function testTarget(target: NotificationTarget) {
  targetError.value = null;
  polls = 0;
  gaveUp.value = false;
  try {
    replaceTarget(await testNotificationTarget(target.id));
    schedulePoll();
  } catch (e) {
    targetError.value = errorText(e);
  }
}

// ---- waiting for test messages ----

let timer: ReturnType<typeof setTimeout> | undefined;
let stopped = false;
let polls = 0;
/** Whether waiting for a test message was given up; the target then shows no answer. */
const gaveUp = ref(false);

/** Fetch again later while a test message is waiting for the worker. */
function schedulePoll() {
  clearTimeout(timer);
  if (stopped || !view.value?.targets.some((x) => x.test_pending)) return;
  if (polls >= TEST_POLL_LIMIT) {
    gaveUp.value = true;
    return;
  }
  timer = setTimeout(poll, TEST_POLL_MS);
}

async function poll() {
  polls += 1;
  try {
    adopt(await getNotifications());
  } catch {
    schedulePoll();
  }
}

onBeforeUnmount(() => {
  stopped = true;
  clearTimeout(timer);
});

function targetStatus(target: NotificationTarget): { text: string; tone: "muted" | "ok" | "bad" } {
  if (target.test_pending && gaveUp.value) return { text: t("notifications.noAnswer"), tone: "bad" };
  if (target.test_pending) return { text: t("notifications.testPending"), tone: "muted" };
  if (target.tested_at === null) return { text: t("notifications.notTested"), tone: "muted" };
  const date = formatDateTime(target.tested_at);
  return target.test_ok
    ? { text: t("notifications.testOk", { date }), tone: "ok" }
    : { text: t("notifications.testFailed", { date }), tone: "bad" };
}

const enabled = computed(() => view.value?.enabled ?? false);
const TONES = { muted: "text-muted", ok: "text-down", bad: "text-danger" } as const;
</script>

<template>
  <Panel :title="t('notifications.title')">
    <Banner v-if="loaded.error.value" tone="warning">{{ t("notifications.loadError") }}</Banner>
    <div v-else-if="view" class="flex flex-col gap-lg">
      <p class="text-muted">{{ t("notifications.intro") }}</p>
      <Banner v-if="!enabled" tone="info" data-test="notifications-off">{{ t("notifications.off") }}</Banner>

      <section class="flex flex-col gap-sm" aria-labelledby="notify-targets">
        <h3 id="notify-targets" class="font-semibold">{{ t("notifications.targetsTitle") }}</h3>
        <Banner v-if="targetError" tone="warning" data-test="target-error">{{ targetError }}</Banner>
        <p v-if="view.targets.length === 0" class="text-[13px] text-muted" data-test="no-targets">
          {{ t("notifications.noTargets") }}
        </p>
        <ul v-else>
          <li
            v-for="target in view.targets"
            :key="target.id"
            data-test="target"
            class="flex flex-wrap items-center gap-x-md gap-y-xs border-b border-line py-sm last:border-b-0"
          >
            <span class="min-w-0 flex-1">
              <span class="block font-medium">{{ kindName(target.kind) }}</span>
              <span class="block text-[13px] text-muted">
                {{ t("notifications.added", { date: formatDateTime(target.created_at) }) }}
              </span>
              <span
                class="block text-[13px]"
                :class="TONES[targetStatus(target).tone]"
                role="status"
                data-test="target-status"
              >{{ targetStatus(target).text }}</span>
            </span>
            <span class="flex gap-sm">
              <AppButton
                data-test="target-test"
                :disabled="!enabled || (target.test_pending && !gaveUp)"
                :aria-label="t('notifications.testFor', { kind: kindName(target.kind) })"
                @click="testTarget(target)"
              >
                {{ t("notifications.test") }}
              </AppButton>
              <AppButton
                data-test="target-remove"
                :aria-label="t('notifications.removeFor', { kind: kindName(target.kind) })"
                @click="removeTarget(target)"
              >
                {{ t("notifications.remove") }}
              </AppButton>
            </span>
          </li>
        </ul>
        <form class="flex flex-col gap-sm" data-test="target-form" @submit.prevent="addTarget">
          <FormField v-slot="{ hintId: urlHintId }" :label="t('notifications.urlLabel')" :hint="t('notifications.urlHint')">
            <TextInput
              v-model="newUrl"
              name="notification-url"
              class="font-mono"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="EXAMPLES[0].url"
              :aria-describedby="urlHintId"
            />
          </FormField>
          <div>
            <AppButton type="submit" variant="primary" data-test="target-add" :disabled="adding || !newUrl.trim()">
              {{ t("notifications.add") }}
            </AppButton>
          </div>
        </form>
        <details class="rounded-base bg-surface px-md py-sm text-[14px]" data-test="apprise-help">
          <summary class="cursor-pointer font-medium">{{ t("notifications.help.title") }}</summary>
          <div class="mt-sm flex flex-col gap-sm">
            <p>{{ t("notifications.help.what") }}</p>
            <ul class="flex flex-col gap-xs">
              <li v-for="example in EXAMPLES" :key="example.url">
                <code class="break-all font-mono">{{ example.url }}</code>: {{ t(`notifications.help.${example.key}`) }}
              </li>
            </ul>
            <p>{{ t("notifications.help.rules") }}</p>
            <p>
              <a :href="APPRISE_WIKI" target="_blank" rel="noopener noreferrer" class="font-semibold text-accent underline">
                {{ t("notifications.help.more") }}
              </a>
            </p>
          </div>
        </details>
      </section>

      <form v-if="form" class="flex flex-col gap-sm" data-test="notify-settings" @submit.prevent="saveSettings">
        <h3 class="font-semibold">{{ t("notifications.whenTitle") }}</h3>
        <Banner v-if="settingsError" tone="warning" data-test="settings-error">{{ settingsError }}</Banner>
        <fieldset class="m-0 flex min-w-0 flex-col gap-sm border-0 p-0" :disabled="savingSettings" data-test="notify-fields">
        <label class="flex items-start gap-sm">
          <input
            type="checkbox"
            class="mt-[5px] size-4 accent-[var(--color-accent)]"
            data-test="notify-relink"
            :checked="form.notify_relink"
            @change="edit('notify_relink', ($event.target as HTMLInputElement).checked)"
          />
          <span>{{ t("notifications.relink") }}</span>
        </label>
        <label class="flex items-start gap-sm">
          <input
            type="checkbox"
            class="mt-[5px] size-4 accent-[var(--color-accent)]"
            data-test="notify-failing"
            :checked="form.notify_sync_failing"
            @change="edit('notify_sync_failing', ($event.target as HTMLInputElement).checked)"
          />
          <span>{{ t("notifications.failing") }}</span>
        </label>
        <label class="flex items-start gap-sm">
          <input
            type="checkbox"
            class="mt-[5px] size-4 accent-[var(--color-accent)]"
            data-test="notify-weekly"
            :checked="form.weekly_enabled"
            @change="edit('weekly_enabled', ($event.target as HTMLInputElement).checked)"
          />
          <span>{{ t("notifications.weekly") }}</span>
        </label>
        <label class="flex items-start gap-sm">
          <input
            type="checkbox"
            class="mt-[5px] size-4 accent-[var(--color-accent)]"
            data-test="notify-monthly"
            :checked="form.monthly_enabled"
            @change="edit('monthly_enabled', ($event.target as HTMLInputElement).checked)"
          />
          <span>{{ t("notifications.monthly") }}</span>
        </label>
        <div class="flex flex-wrap gap-md">
          <label class="flex flex-col gap-xs text-[13px] font-medium">
            {{ t("notifications.weekday") }}
            <select
              class="field text-[15px] font-normal"
              data-test="notify-weekday"
              :value="form.weekly_weekday"
              :disabled="!form.weekly_enabled"
              @change="edit('weekly_weekday', Number(($event.target as HTMLSelectElement).value))"
            >
              <option v-for="d in WEEKDAYS" :key="d" :value="d">{{ t(`notifications.weekdays.${d}`) }}</option>
            </select>
          </label>
          <label class="flex flex-col gap-xs text-[13px] font-medium">
            {{ t("notifications.hour") }}
            <select
              class="field text-[15px] font-normal"
              data-test="notify-hour"
              :value="form.summary_hour"
              :disabled="!form.weekly_enabled && !form.monthly_enabled"
              @change="edit('summary_hour', Number(($event.target as HTMLSelectElement).value))"
            >
              <option v-for="h in HOURS" :key="h" :value="h">{{ String(h).padStart(2, "0") }}:00</option>
            </select>
          </label>
        </div>
        </fieldset>
        <div class="flex items-center gap-md">
          <AppButton type="submit" variant="primary" data-test="notify-save" :disabled="savingSettings || !dirty">
            {{ t("notifications.save") }}
          </AppButton>
          <span v-if="savedSettings" role="status" class="text-[13px] text-muted" data-test="notify-saved">
            {{ t("notifications.saved") }}
          </span>
        </div>
      </form>
    </div>
  </Panel>
</template>
