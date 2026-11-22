<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { safeNext } from "../../api/client";
import { getAuthConfig, localLogin } from "../../api/endpoints";
import AppButton from "../../components/AppButton.vue";
import Banner from "../../components/Banner.vue";
import FormField from "../../components/FormField.vue";
import TextInput from "../../components/TextInput.vue";
import { useAsync } from "../../composables/useAsync";
import { errorText } from "../../lib/apiErrors";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();

/** Where to go after logging in; only paths on this site. */
const next = computed(() => {
  const value = route.query.next;
  return safeNext(Array.isArray(value) ? value[0] : value);
});

const config = useAsync(() => getAuthConfig());
const hasLocal = computed(() => config.data.value?.methods.includes("local") ?? false);
const hasOidc = computed(() => config.data.value?.methods.includes("oidc") ?? false);
const isDev = computed(() => config.data.value?.methods.includes("dev") ?? false);
/** The server's login: the provider for OIDC, or at once in dev mode. */
const serverLogin = computed(() => `/auth/login?next=${encodeURIComponent(next.value)}`);

// Until the first admin exists, nobody can log in.
watch(config.data, (c) => {
  if (c?.setup_required) void router.replace("/setup");
});

const identifier = ref("");
const password = ref("");
const busy = ref(false);
const error = ref<string | null>(null);

async function submit() {
  if (!identifier.value.trim() || !password.value) return;
  error.value = null;
  busy.value = true;
  try {
    await localLogin(identifier.value.trim(), password.value);
    // A full load, so every page starts from the new session.
    window.location.assign(next.value);
  } catch (e) {
    error.value = errorText(e);
    password.value = "";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <h1 class="text-center text-[18px] font-bold">{{ t("auth.login.title") }}</h1>
  <Banner v-if="config.error.value" tone="warning">{{ t("auth.configError") }}</Banner>
  <template v-else-if="config.data.value && !config.data.value.setup_required">
    <section class="card flex flex-col gap-md p-lg">
      <form v-if="hasLocal" class="flex flex-col gap-md" data-test="login-form" @submit.prevent="submit">
        <Banner v-if="error" tone="warning" data-test="login-error">{{ error }}</Banner>
        <FormField :label="t('auth.fields.identifier')">
          <TextInput
            v-model="identifier"
            name="username"
            autocomplete="username"
            autocapitalize="none"
            spellcheck="false"
            required
          />
        </FormField>
        <FormField :label="t('auth.fields.password')">
          <TextInput v-model="password" type="password" name="password" autocomplete="current-password" required />
        </FormField>
        <AppButton type="submit" variant="primary" data-test="login-submit" :disabled="busy || !identifier.trim() || !password">
          {{ t("auth.login.submit") }}
        </AppButton>
      </form>
      <p v-if="hasLocal && hasOidc" class="text-center text-[13px] text-muted">{{ t("auth.or") }}</p>
      <AppButton v-if="hasOidc" :href="serverLogin" :variant="hasLocal ? 'secondary' : 'primary'" data-test="oidc-login">
        {{ t("auth.login.oidc", { name: config.data.value.oidc_name ?? "SSO" }) }}
      </AppButton>
      <AppButton v-if="isDev" :href="serverLogin" variant="primary" data-test="dev-login">
        {{ t("auth.login.dev") }}
      </AppButton>
    </section>
    <p v-if="config.data.value.registration_open" class="text-center" data-test="register-link">
      {{ t("auth.login.noAccount") }}
      <RouterLink to="/register" class="font-semibold text-accent hover:underline">{{ t("auth.login.register") }}</RouterLink>
    </p>
    <p v-if="hasLocal" class="text-center text-[13px] text-muted">{{ t("auth.login.forgot") }}</p>
  </template>
</template>
