<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { ApiError } from "../../api/client";
import { checkToken, getAuthConfig, register } from "../../api/endpoints";
import AppButton from "../../components/AppButton.vue";
import Banner from "../../components/Banner.vue";
import NewAccountFields from "../../components/NewAccountFields.vue";
import { useAsync } from "../../composables/useAsync";
import { cleanAccount, emptyAccount } from "../../lib/accounts";
import { errorText } from "../../lib/apiErrors";
import { formatDateTime } from "../../lib/format";

const { t } = useI18n();
const route = useRoute();

/** The invite token from the link, or null for open registration. */
const invite = computed(() => (typeof route.params.token === "string" && route.params.token ? route.params.token : null));

/** Whether the form may be shown: a working invite, or open registration. */
const access = useAsync(async (): Promise<{ ok: boolean; expires: string | null }> => {
  if (invite.value) {
    try {
      const info = await checkToken(invite.value);
      return { ok: info.kind === "invite", expires: info.expires_at };
    } catch (e) {
      if (e instanceof ApiError && (e.status === 410 || e.status === 404)) return { ok: false, expires: null };
      throw e;
    }
  }
  const config = await getAuthConfig();
  return { ok: config.registration_open, expires: null };
});

/** Take the used link out of the address bar; the token stays in this page's memory. */
onMounted(() => {
  if (invite.value) window.history.replaceState(window.history.state, "", `${import.meta.env.BASE_URL}register`);
});

const account = ref(emptyAccount());
const busy = ref(false);
const error = ref<string | null>(null);

async function submit() {
  error.value = null;
  busy.value = true;
  try {
    await register(cleanAccount(account.value), invite.value ?? undefined);
    // replace: the used invite link must not stay in the history
    window.location.replace(import.meta.env.BASE_URL);
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <h1 class="text-center text-[18px] font-bold">{{ t("auth.register.title") }}</h1>
  <Banner v-if="access.error.value" tone="warning">{{ t("auth.configError") }}</Banner>
  <template v-else-if="access.data.value">
    <section v-if="!access.data.value.ok" class="card flex flex-col items-start gap-md p-lg" data-test="register-closed">
      <p>{{ invite ? t("errors.token_invalid") : t("auth.register.closed") }}</p>
      <AppButton to="/login">{{ t("auth.toLogin") }}</AppButton>
    </section>
    <form v-else class="card flex flex-col gap-md p-lg" data-test="register-form" @submit.prevent="submit">
      <p v-if="access.data.value.expires" class="text-[13px] text-muted">
        {{ t("auth.register.inviteUntil", { date: formatDateTime(access.data.value.expires) }) }}
      </p>
      <Banner v-if="error" tone="warning" data-test="register-error">{{ error }}</Banner>
      <NewAccountFields v-model="account" />
      <AppButton
        type="submit"
        variant="primary"
        data-test="register-submit"
        :disabled="busy || !account.username.trim() || !account.password"
      >
        {{ t("auth.register.submit") }}
      </AppButton>
    </form>
    <p class="text-center">
      {{ t("auth.register.haveAccount") }}
      <RouterLink to="/login" class="font-semibold text-accent hover:underline">{{ t("auth.register.logIn") }}</RouterLink>
    </p>
  </template>
</template>
