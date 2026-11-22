<script setup lang="ts">
import { watch } from "vue";
import { useI18n } from "vue-i18n";
import { useMe } from "../composables/useMe";
import { householdIdOf, householdScope, useScope } from "../composables/useScope";

const { t } = useI18n();
const { me } = useMe();
const { scope, setScope, resetScope } = useScope();

function onChange(event: Event) {
  setScope((event.target as HTMLSelectElement).value);
}

// A household the user is not in (any more) falls back to "me".
watch(
  [me, scope],
  ([user, current]) => {
    if (!user || current === "me") return;
    const id = householdIdOf(current);
    if (id === null || !user.households.some((h) => h.id === id)) void resetScope();
  },
  { immediate: true },
);
</script>

<template>
  <span class="relative inline-flex w-fit min-w-0 max-w-full items-center">
    <select
      :aria-label="t('scope.label')"
      :value="scope"
      class="min-w-0 max-w-full cursor-pointer appearance-none truncate rounded-base bg-transparent py-xs pl-xs pr-[26px] text-[18px] font-bold text-fg hover:bg-raised"
      @change="onChange"
    >
      <option value="me">{{ t("scope.me") }}</option>
      <option v-for="h in me?.households ?? []" :key="h.id" :value="householdScope(h.id)">
        {{ h.name }}
      </option>
    </select>
    <svg
      class="pointer-events-none absolute right-[6px] size-[14px]"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2.5"
      aria-hidden="true"
    >
      <path d="m6 9 6 6 6-6" />
    </svg>
  </span>
</template>
