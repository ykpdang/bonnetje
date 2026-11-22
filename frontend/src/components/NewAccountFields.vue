<script setup lang="ts">
import { useI18n } from "vue-i18n";
import type { NewAccount } from "../api/types";
import FormField from "./FormField.vue";
import TextInput from "./TextInput.vue";

/** The fields of a new local account: username, email, display name and password. */
const account = defineModel<Required<NewAccount>>({ required: true });
withDefaults(defineProps<{ withPassword?: boolean }>(), { withPassword: true });

const { t } = useI18n();
</script>

<template>
  <FormField v-slot="{ hintId }" :label="t('auth.fields.username')" :hint="t('auth.hints.username')">
    <TextInput
      v-model="account.username"
      name="username"
      autocomplete="username"
      autocapitalize="none"
      spellcheck="false"
      pattern="[A-Za-z0-9._\-]{1,64}"
      maxlength="64"
      required
      :aria-describedby="hintId"
    />
  </FormField>
  <FormField :label="t('auth.fields.email')" optional>
    <TextInput v-model="account.email" type="email" name="email" autocomplete="email" maxlength="254" />
  </FormField>
  <FormField v-slot="{ hintId }" :label="t('auth.fields.displayName')" :hint="t('auth.hints.displayName')" optional>
    <TextInput v-model="account.display_name" name="name" autocomplete="name" maxlength="100" :aria-describedby="hintId" />
  </FormField>
  <FormField v-if="withPassword" v-slot="{ hintId }" :label="t('auth.fields.password')" :hint="t('auth.hints.password')">
    <TextInput
      v-model="account.password"
      type="password"
      name="new-password"
      autocomplete="new-password"
      required
      :aria-describedby="hintId"
    />
  </FormField>
</template>
