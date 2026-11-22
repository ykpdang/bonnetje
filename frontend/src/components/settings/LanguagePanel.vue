<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { LANGUAGES, setLanguage, type Language } from "../../i18n";
import Panel from "../Panel.vue";

/**
 * Choose the UI language for this browser.
 *
 * The title and the language names are the same in every language, so
 * someone who cannot read the current language can still find them.
 */
const { locale } = useI18n();

const languages = Object.keys(LANGUAGES) as Language[];
</script>

<template>
  <Panel title="Language / Taal">
    <div class="segmented w-fit" role="group" aria-label="Language / Taal">
      <button
        v-for="language in languages"
        :key="language"
        type="button"
        :lang="language"
        :data-test="`language-${language}`"
        :aria-pressed="locale === language"
        class="segment"
        @click="setLanguage(language)"
      >
        {{ LANGUAGES[language] }}
      </button>
    </div>
  </Panel>
</template>
