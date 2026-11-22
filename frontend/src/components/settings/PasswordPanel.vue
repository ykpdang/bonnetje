<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { changePassword } from "../../api/endpoints";
import { errorText } from "../../lib/apiErrors";
import AppButton from "../AppButton.vue";
import Banner from "../Banner.vue";
import FormField from "../FormField.vue";
import Panel from "../Panel.vue";
import TextInput from "../TextInput.vue";

/** Change the password of a local account. Other devices are logged out by the server. */
const { t } = useI18n();

const current = ref("");
const next = ref("");
const repeat = ref("");
const busy = ref(false);
const error = ref<string | null>(null);
const saved = ref(false);

async function submit() {
  error.value = null;
  saved.value = false;
  if (next.value !== repeat.value) {
    error.value = t("auth.reset.mismatch");
    return;
  }
  busy.value = true;
  try {
    await changePassword(current.value, next.value);
    current.value = next.value = repeat.value = "";
    saved.value = true;
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <Panel :title="t('password.title')">
    <form class="flex max-w-[26rem] flex-col gap-md" data-test="password-form" @submit.prevent="submit">
      <Banner v-if="error" tone="warning" data-test="password-error">{{ error }}</Banner>
      <Banner v-if="saved" tone="info" data-test="password-saved">{{ t("password.saved") }}</Banner>
      <FormField :label="t('auth.fields.currentPassword')">
        <TextInput v-model="current" type="password" name="current-password" autocomplete="current-password" required />
      </FormField>
      <FormField v-slot="{ hintId }" :label="t('auth.fields.newPassword')" :hint="t('auth.hints.password')">
        <TextInput
          v-model="next"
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
      <div>
        <AppButton type="submit" variant="primary" data-test="password-submit" :disabled="busy || !current || !next || !repeat">
          {{ t("password.submit") }}
        </AppButton>
      </div>
    </form>
  </Panel>
</template>
