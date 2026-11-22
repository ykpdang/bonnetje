<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { THEMES, setTheme, theme } from "../../theme/theme";
import Panel from "../Panel.vue";

/** Choose the color theme for this browser: follow the system, or light or dark. */
const { t } = useI18n();
</script>

<template>
  <Panel :title="t('settings.themeTitle')">
    <div class="segmented w-fit" role="group" :aria-label="t('settings.themeTitle')">
      <button
        v-for="choice in THEMES"
        :key="choice"
        type="button"
        :data-test="`theme-${choice}`"
        :aria-pressed="theme === choice"
        class="segment"
        @click="setTheme(choice)"
      >
        {{ t(`settings.theme.${choice}`) }}
      </button>
    </div>
  </Panel>
</template>
