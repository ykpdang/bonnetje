<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ApiError } from "../api/client";
import { linkAhAccount, logout, syncNow, unlinkAhAccount } from "../api/endpoints";
import { forgetStoredAnswers } from "../api/storedAnswers";
import type { AhAccount, Platform } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppDialog from "../components/AppDialog.vue";
import Banner from "../components/Banner.vue";
import Panel from "../components/Panel.vue";
import TextInput from "../components/TextInput.vue";
import AccountDataPanel from "../components/settings/AccountDataPanel.vue";
import LanguagePanel from "../components/settings/LanguagePanel.vue";
import NotificationsPanel from "../components/settings/NotificationsPanel.vue";
import PasswordPanel from "../components/settings/PasswordPanel.vue";
import StorePanel from "../components/settings/StorePanel.vue";
import ThemePanel from "../components/settings/ThemePanel.vue";
import { useMe } from "../composables/useMe";
import { useSyncWatch } from "../composables/useSyncWatch";
import { formatDateTime } from "../lib/format";

const { t } = useI18n();
const { me } = useMe();

const { account, loadFailed, refresh, adopt } = useSyncWatch(true);
/** The i18n key of the last failed action, or null. */
const actionError = ref<string | null>(null);
const pasted = ref("");
const busy = ref(false);

const syncing = computed(() => account.value !== null && account.value.sync.state !== "idle");
const linked = computed(() => account.value !== null && account.value.status !== "not_linked");

const platforms: Platform[] = ["ios", "android"];
/** The phone type the user picked, or null to follow the linked account. */
const picked = ref<Platform | null>(null);
/** The phone type to link as: the user's pick, else the linked one, else iPhone. */
const platform = computed<Platform>(() => picked.value ?? account.value?.platform ?? "ios");
/** Linking as another phone type than the linked one replaces that link. */
const switching = computed(
  () => linked.value && account.value?.platform != null && account.value.platform !== platform.value,
);

// ---- actions ----

const errorKeys: Record<string, string> = {
  no_code_found: "settings.errors.no_code_found",
  code_exchange_failed: "settings.errors.code_exchange_failed",
  not_linked: "settings.errors.not_linked",
  invalid_request: "settings.errors.invalid_request",
  ah_unavailable: "settings.errors.ah_unavailable",
  payload_too_large: "settings.errors.payload_too_large",
};

/**
 * Run an action that returns the new account.
 *
 * A failure shows the message for its error code. A `not_linked` conflict
 * also reloads the account.
 *
 * :return: whether the action succeeded.
 */
async function run(action: () => Promise<AhAccount | void>): Promise<boolean> {
  actionError.value = null;
  busy.value = true;
  try {
    const next = await action();
    if (next) adopt(next);
    return true;
  } catch (e) {
    const detail = e instanceof ApiError ? e.detail : "";
    actionError.value = errorKeys[detail] ?? "settings.errors.generic";
    if (detail === "not_linked") await refresh();
    return false;
  } finally {
    busy.value = false;
  }
}

async function link() {
  const text = pasted.value;
  if (!text.trim()) return;
  if (await run(() => linkAhAccount(text, platform.value))) {
    pasted.value = "";
    picked.value = null;
  }
}

const sync = () => run(() => syncNow());

async function unlink() {
  await run(async () => {
    await unlinkAhAccount();
    await refresh();
  });
}

async function logOut() {
  actionError.value = null;
  try {
    const { redirect } = await logout();
    await forgetStoredAnswers();
    // Replace, so Back does not return to this page with the account's data.
    window.location.replace(redirect);
  } catch {
    actionError.value = "settings.errors.generic";
  }
}

const confirmOpen = ref(false);

async function confirmUnlink() {
  confirmOpen.value = false;
  await unlink();
}

// ---- display ----

const statusLabel = computed(() => {
  switch (account.value?.status) {
    case "ok":
      return t("settings.status.ok");
    case "needs_relink":
      return t("settings.status.needs_relink");
    default:
      return t("settings.status.not_linked");
  }
});

const syncLabel = computed(() => {
  const state = account.value?.sync.state;
  if (state === "queued") return t("settings.sync.queued");
  if (state === "running") return t("settings.sync.running");
  return "";
});

const progress = computed(() => {
  const s = account.value?.sync;
  if (!s || s.state === "idle") return "";
  return s.total === null
    ? t("settings.sync.doneOnly", { done: s.done })
    : t("settings.sync.progress", { done: s.done, total: s.total });
});

const lastSync = computed(() => {
  const at = account.value?.last_sync_at;
  return at ? formatDateTime(at) : t("settings.never");
});
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.settings") }}</h1>
    <Banner v-if="loadFailed" tone="warning">{{ t("settings.loadError") }}</Banner>
    <Banner v-if="actionError" tone="warning" data-test="link-error">{{ t(actionError) }}</Banner>

    <Panel id="ah-account" :title="t('settings.accountTitle')" class="scroll-mt-lg">
      <dl class="grid grid-cols-[auto_1fr] gap-x-xl gap-y-sm">
        <dt class="text-muted">{{ t("settings.statusLabel") }}</dt>
        <dd data-test="status" class="font-bold">{{ statusLabel }}</dd>
        <template v-if="linked && account?.platform">
          <dt class="text-muted">{{ t("settings.platformLabel") }}</dt>
          <dd data-test="platform">{{ t(`settings.platform.${account.platform}`) }}</dd>
        </template>
        <dt class="text-muted">{{ t("settings.lastSync") }}</dt>
        <dd data-test="last-sync">{{ lastSync }}</dd>
      </dl>
      <p v-if="linked && account?.platform" class="mt-sm text-[13px] text-muted" data-test="switch-platform">
        {{ t("settings.switchPlatform") }}
      </p>

      <Banner
        v-if="account?.status === 'needs_relink'"
        tone="warning"
        class="mt-md"
        data-test="needs-relink"
      >
        {{ t("settings.needsRelink") }}
      </Banner>
      <Banner v-if="account?.last_sync_error" tone="warning" class="mt-md" data-test="last-error">
        {{ t("settings.lastError", { error: account.last_sync_error }) }}
      </Banner>
      <Banner v-if="account?.last_sync_warning" tone="info" class="mt-md" data-test="last-warning">
        {{ t("settings.lastWarning", { warning: account.last_sync_warning }) }}
      </Banner>

      <div v-if="linked" class="mt-md flex flex-col gap-sm">
        <p v-if="syncLabel" data-test="sync-state" role="status" class="font-semibold">
          {{ syncLabel }}
        </p>
        <p v-if="progress" data-test="progress" class="text-[13px] text-muted">{{ progress }}</p>
        <div class="flex flex-wrap gap-sm">
          <AppButton variant="primary" data-test="sync-now" :disabled="busy || syncing" @click="sync">
            {{ t("settings.syncNow") }}
          </AppButton>
          <AppButton data-test="unlink" :disabled="busy" @click="confirmOpen = true">
            {{ t("settings.unlink") }}
          </AppButton>
        </div>
      </div>
    </Panel>

    <Panel :title="t('settings.linkTitle')">
      <div class="mb-md flex flex-col gap-xs">
        <span id="phone-choice" class="text-[13px] text-muted">{{ t("settings.phoneChoice") }}</span>
        <div
          class="segmented w-fit"
          role="group"
          aria-labelledby="phone-choice"
          aria-describedby="phone-help"
        >
          <button
            v-for="p in platforms"
            :key="p"
            type="button"
            :data-test="`platform-${p}`"
            :aria-pressed="platform === p"
            class="segment"
            @click="picked = p"
          >
            {{ t(`settings.platform.${p}`) }}
          </button>
        </div>
        <p id="phone-help" class="text-[13px] text-muted">{{ t("settings.phoneHelp") }}</p>
        <Banner v-if="switching" tone="info" data-test="relink-as">
          {{
            t("settings.relinkAs", {
              chosen: t(`settings.platform.${platform}`),
              current: t(`settings.platform.${account?.platform}`),
            })
          }}
        </Banner>
      </div>
      <Banner tone="info" data-test="browser-note" class="mb-md">{{ t("settings.browserNote") }}</Banner>
      <ol class="mb-lg flex list-decimal flex-col gap-xs pl-xl marker:font-semibold marker:text-accent">
        <li>{{ t("settings.step1") }}</li>
        <li>{{ t("settings.step2") }}</li>
        <li>{{ t("settings.step3") }}</li>
        <li>{{ t("settings.step4") }}</li>
        <li>{{ t("settings.step5") }}</li>
      </ol>

      <AppButton
        v-if="account"
        variant="primary"
        data-test="login-link"
        :href="account.login_urls[platform]"
        target="_blank"
        rel="noopener noreferrer"
      >
        {{ t("settings.openLogin") }}
      </AppButton>

      <form class="mt-md flex flex-col gap-sm" @submit.prevent="link">
        <label class="flex flex-col gap-xs">
          <span class="text-[13px] text-muted">{{ t("settings.pasteLabel") }}</span>
          <TextInput
            v-model="pasted"
            multiline
            name="ah-login-text"
            rows="6"
            autocomplete="off"
            spellcheck="false"
            class="font-mono"
          />
        </label>
        <p class="text-[13px] text-muted">{{ t("settings.privacy") }}</p>
        <div>
          <AppButton type="submit" variant="primary" data-test="link" :disabled="busy || !pasted.trim()">
            {{ t("settings.link") }}
          </AppButton>
        </div>
      </form>
    </Panel>

    <Panel :title="t('settings.dataTitle')">
      <p class="mb-md text-muted">{{ t("settings.dataHelp") }}</p>
      <div>
        <AppButton to="/data" data-test="data-quality-link">{{ t("settings.dataLink") }}</AppButton>
      </div>
    </Panel>

    <StorePanel />

    <NotificationsPanel />

    <LanguagePanel />

    <ThemePanel />

    <PasswordPanel v-if="me?.has_password" />

    <Panel :title="t('settings.sessionTitle')">
      <AppButton data-test="logout" @click="logOut">{{ t("settings.logout") }}</AppButton>
    </Panel>

    <AccountDataPanel />

    <AppDialog
      v-model:open="confirmOpen"
      :title="t('settings.unlinkTitle')"
      :description="t('settings.unlinkBody')"
      :cancel-label="t('settings.cancel')"
      @submit="confirmUnlink"
    >
      <template #actions>
        <AppButton type="submit" variant="danger" data-test="confirm-unlink">
          {{ t("settings.unlink") }}
        </AppButton>
      </template>
    </AppDialog>
  </div>
</template>
