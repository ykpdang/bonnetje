<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ACCOUNT_EXPORT_URL, deleteAccount } from "../../api/endpoints";
import { forgetStoredAnswers } from "../../api/storedAnswers";
import { useMe } from "../../composables/useMe";
import { errorText } from "../../lib/apiErrors";
import AppButton from "../AppButton.vue";
import AppDialog from "../AppDialog.vue";
import Banner from "../Banner.vue";
import FormField from "../FormField.vue";
import Panel from "../Panel.vue";
import TextInput from "../TextInput.vue";

/**
 * Download all of one's own data, and delete the account after typing a confirmation.
 *
 * The demo has no download: its data lives in the browser, and a download goes to the server.
 */
const { t } = useI18n();
const { me } = useMe();
const demo = import.meta.env.VITE_DEMO === "1";

/** The server's phrase for an account without email and name; it is compared as is, so not translated. */
const FALLBACK_PHRASE = "delete my account";

/**
 * What the user may type to delete, as the server decides: the email, else the
 * display name, else the fixed phrase. The API reports the username as the
 * display name when none is stored, so for an account without email whose name
 * equals its username both the name and the fixed phrase are accepted.
 */
const phrases = computed(() => {
  const user = me.value;
  if (!user) return [];
  if (user.email) return [user.email];
  if (!user.display_name) return [FALLBACK_PHRASE];
  return user.display_name === user.username ? [user.display_name, FALLBACK_PHRASE] : [user.display_name];
});
const phrase = computed(() => phrases.value[0] ?? "");

const open = ref(false);
const typed = ref("");
const busy = ref(false);
const error = ref<string | null>(null);
const matches = computed(() =>
  phrases.value.some((p) => typed.value.trim().toLowerCase() === p.trim().toLowerCase()),
);

watch(open, (isOpen) => {
  if (isOpen) {
    typed.value = "";
    error.value = null;
  }
});

async function confirmDelete() {
  if (!matches.value) return;
  error.value = null;
  busy.value = true;
  try {
    await deleteAccount(typed.value.trim());
    await forgetStoredAnswers();
    // The demo has no login: a reload starts it again with fresh data.
    const base = import.meta.env.BASE_URL;
    window.location.assign(demo ? base : `${base}login`);
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <Panel v-if="!demo" :title="t('accountData.title')">
    <p class="mb-md text-muted">{{ t("accountData.exportHelp") }}</p>
    <div>
      <AppButton :href="ACCOUNT_EXPORT_URL" download data-test="export-account">{{ t("accountData.export") }}</AppButton>
    </div>
  </Panel>

  <section class="card flex flex-col gap-md border border-danger p-lg md:px-[20px] md:py-[18px]" aria-labelledby="danger-zone">
    <h2 id="danger-zone" class="text-[16px] font-bold text-danger">{{ t("accountData.dangerTitle") }}</h2>
    <p class="text-muted">{{ t("accountData.deleteHelp") }}</p>
    <div>
      <AppButton variant="danger" data-test="delete-account" :disabled="!me" @click="open = true">{{ t("accountData.delete") }}</AppButton>
    </div>
  </section>

  <AppDialog
    v-model:open="open"
    :title="t('accountData.deleteTitle')"
    :description="t('accountData.deleteBody')"
    :cancel-label="t('settings.cancel')"
    @submit="confirmDelete"
  >
    <Banner v-if="error" tone="warning" data-test="delete-error">{{ error }}</Banner>
    <FormField :label="t('accountData.typeToConfirm', { phrase })">
      <TextInput v-model="typed" name="confirm" autocomplete="off" autocapitalize="none" spellcheck="false" data-test="delete-confirm" />
    </FormField>
    <template #actions>
      <AppButton type="submit" variant="danger" data-test="confirm-delete" :disabled="busy || !matches">
        {{ t("accountData.deleteForever") }}
      </AppButton>
    </template>
  </AppDialog>
</template>
