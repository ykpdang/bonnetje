<script setup lang="ts">
import { useI18n } from "vue-i18n";
import EmptyState from "../components/EmptyState.vue";

const { t } = useI18n();
</script>

<template>
  <EmptyState
    :title="t('notFound.title')"
    :body="t('notFound.body')"
    :action-label="t('notFound.home')"
    action-to="/"
    data-test="not-found"
  />
</template>
