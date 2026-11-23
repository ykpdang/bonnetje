<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { ApiError } from "../../api/client";
import { checkToken, resetPassword } from "../../api/endpoints";
import AppButton from "../../components/AppButton.vue";
import Banner from "../../components/Banner.vue";
import FormField from "../../components/FormField.vue";
import TextInput from "../../components/TextInput.vue";
import { useAsync } from "../../composables/useAsync";
import { errorText } from "../../lib/apiErrors";

const { t } = useI18n();
const route = useRoute();
const token = String(route.params.token);

/** Whether the link still works, checked before the form is filled in. */
const valid = useAsync(async () => {
  try {
    return (await checkToken(token)).kind === "reset";
  } catch (e) {
    if (e instanceof ApiError && (e.status === 410 || e.status === 404)) return false;
    throw e;
  }
});

/** Take the used link out of the address bar; the token stays in this page's memory. */
onMounted(() => window.history.replaceState(window.history.state, "", `${import.meta.env.BASE_URL}reset-password`));

const password = ref("");
const repeat = ref("");
const busy = ref(false);
const error = ref<string | null>(null);

async function submit() {
  error.value = null;
  if (password.value !== repeat.value) {
    error.value = t("auth.reset.mismatch");
    return;
  }
  busy.value = true;
  try {
    await resetPassword(token, password.value);
    // replace: the used reset link must not stay in the history
    window.location.replace(import.meta.env.BASE_URL);
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <h1 class="text-center text-[18px] font-bold">{{ t("auth.reset.title") }}</h1>
  <Banner v-if="valid.error.value" tone="warning">{{ t("auth.configError") }}</Banner>
  <template v-else-if="valid.data.value !== null">
    <section v-if="!valid.data.value" class="card flex flex-col items-start gap-md p-lg" data-test="reset-invalid">
      <p>{{ t("errors.token_invalid") }}</p>
      <AppButton to="/login">{{ t("auth.toLogin") }}</AppButton>
    </section>
    <form v-else class="card flex flex-col gap-md p-lg" data-test="reset-form" @submit.prevent="submit">
      <Banner v-if="error" tone="warning" data-test="reset-error">{{ error }}</Banner>
      <FormField v-slot="{ hintId }" :label="t('auth.fields.newPassword')" :hint="t('auth.hints.password')">
        <TextInput
          v-model="password"
          type="password"
          name="new-password"
          autocomplete="new-password"
          required
          :aria-describedby="hintId"
        />
      </FormField>
      <FormField :label="t('auth.fields.repeatPassword')">
        <TextInput v-model="repeat" type="password" name="repeat-password" autocomplete="new-password" required />
      </FormField>
      <AppButton type="submit" variant="primary" data-test="reset-submit" :disabled="busy || !password || !repeat">
        {{ t("auth.reset.submit") }}
      </AppButton>
    </form>
  </template>
</template>
