<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { getAuthConfig, setupLocal, setupOidc } from "../../api/endpoints";
import AppButton from "../../components/AppButton.vue";
import Banner from "../../components/Banner.vue";
import FormField from "../../components/FormField.vue";
import NewAccountFields from "../../components/NewAccountFields.vue";
import TextInput from "../../components/TextInput.vue";
import { useAsync } from "../../composables/useAsync";
import { cleanAccount, emptyAccount } from "../../lib/accounts";
import { errorText } from "../../lib/apiErrors";

const { t } = useI18n();

const config = useAsync(() => getAuthConfig());
const hasLocal = computed(() => config.data.value?.methods.includes("local") ?? false);
const hasOidc = computed(() => config.data.value?.methods.includes("oidc") ?? false);

const token = ref("");
const account = ref(emptyAccount());
const busy = ref(false);
const error = ref<string | null>(null);

/** Run a setup request; on success the browser goes where it says. */
async function run(action: () => Promise<string>) {
  error.value = null;
  busy.value = true;
  try {
    window.location.assign(await action());
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

const createLocal = () =>
  run(async () => {
    await setupLocal(token.value.trim(), cleanAccount(account.value));
    return import.meta.env.BASE_URL;
  });

const startOidc = () => run(async () => (await setupOidc(token.value.trim())).redirect);
</script>

<template>
  <h1 class="text-center text-[18px] font-bold">{{ t("auth.setup.title") }}</h1>
  <Banner v-if="config.error.value" tone="warning">{{ t("auth.configError") }}</Banner>
  <template v-else-if="config.data.value">
    <section v-if="!config.data.value.setup_required" class="card flex flex-col items-start gap-md p-lg" data-test="setup-done">
      <p>{{ t("auth.setup.done") }}</p>
      <AppButton to="/login" variant="primary">{{ t("auth.toLogin") }}</AppButton>
    </section>
    <form
      v-else
      class="card flex flex-col gap-md p-lg"
      data-test="setup-form"
      @submit.prevent="hasLocal ? createLocal() : startOidc()"
    >
      <p class="text-muted">{{ t("auth.setup.intro") }}</p>
      <Banner v-if="error" tone="warning" data-test="setup-error">{{ error }}</Banner>
      <FormField v-slot="{ hintId }" :label="t('auth.fields.setupToken')" :hint="t('auth.hints.setupToken')">
        <TextInput v-model="token" name="setup-token" autocomplete="off" spellcheck="false" required :aria-describedby="hintId" />
      </FormField>
      <template v-if="hasLocal">
        <NewAccountFields v-model="account" />
        <AppButton
          type="submit"
          variant="primary"
          data-test="setup-submit"
          :disabled="busy || !token.trim() || !account.username.trim() || !account.password"
        >
          {{ t("auth.setup.submit") }}
        </AppButton>
      </template>
      <template v-if="hasOidc">
        <p v-if="hasLocal" class="text-center text-[13px] text-muted">{{ t("auth.or") }}</p>
        <p class="text-[13px] text-muted">{{ t("auth.setup.oidcHelp") }}</p>
        <AppButton
          :variant="hasLocal ? 'secondary' : 'primary'"
          data-test="setup-oidc"
          :disabled="busy || !token.trim()"
          @click="startOidc"
        >
          {{ t("auth.setup.oidc") }}
        </AppButton>
      </template>
    </form>
  </template>
</template>
