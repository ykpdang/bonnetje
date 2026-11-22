<script setup lang="ts">
import { useI18n } from "vue-i18n";

/** The frame of the login and account pages: the app name over one narrow column, no navigation. */
const { t } = useI18n();
</script>

<template>
  <div class="min-h-screen bg-surface px-lg py-[40px] text-fg">
    <main class="mx-auto flex w-full max-w-[26rem] flex-col gap-lg">
      <p class="text-center text-[22px] font-bold">{{ t("app.name") }}</p>
      <slot />
    </main>
  </div>
</template>
