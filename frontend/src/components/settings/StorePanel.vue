<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { chooseStore, clearStore, getMyStore, searchStores } from "../../api/endpoints";
import type { StoreInfo } from "../../api/types";
import { useAsync } from "../../composables/useAsync";
import { errorText } from "../../lib/apiErrors";
import { storeAddress } from "../../lib/stores";
import AppButton from "../AppButton.vue";
import Banner from "../Banner.vue";
import Panel from "../Panel.vue";
import TextInput from "../TextInput.vue";

/**
 * Pick "my store": search AH's stores by postal code or place, pick one, or
 * remove it. Product pages, alternatives and lists then say what that store
 * carries. Hidden when the instance has it switched off.
 */
const { t } = useI18n();

const mine = useAsync(() => getMyStore());
const store = computed(() => mine.data.value?.store ?? null);

const query = ref("");
const results = ref<StoreInfo[] | null>(null);
/** Searching again while a store is picked, to replace it. */
const changing = ref(false);
const busy = ref(false);
const error = ref<string | null>(null);

const searching = computed(() => store.value === null || changing.value);

async function act(action: () => Promise<void>) {
  error.value = null;
  busy.value = true;
  try {
    await action();
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

const search = () =>
  act(async () => {
    const text = query.value.trim();
    if (text.length < 2) return;
    results.value = await searchStores(text);
  });

const pick = (found: StoreInfo) =>
  act(async () => {
    mine.data.value = await chooseStore(found.id);
    results.value = null;
    query.value = "";
    changing.value = false;
  });

const remove = () =>
  act(async () => {
    await clearStore();
    mine.data.value = { available: true, store: null };
    changing.value = false;
  });

function cancel() {
  changing.value = false;
  results.value = null;
  error.value = null;
}
</script>

<template>
  <Panel v-if="mine.error.value || mine.data.value?.available" :title="t('store.title')">
    <Banner v-if="mine.error.value" tone="warning">{{ t("store.loadError") }}</Banner>
    <div v-else class="flex flex-col gap-md">
      <Banner v-if="error" tone="warning" data-test="store-error">{{ error }}</Banner>

      <div v-if="store" class="flex flex-wrap items-center gap-sm" data-test="my-store">
        <span class="min-w-0 flex-1">
          <span class="block font-semibold">{{ store.name ?? storeAddress(store) }}</span>
          <span class="block text-[13px] text-muted">{{ storeAddress(store) }}</span>
        </span>
        <AppButton v-if="!changing" data-test="store-change" :disabled="busy" @click="changing = true">
          {{ t("store.change") }}
        </AppButton>
        <AppButton data-test="store-clear" :disabled="busy" @click="remove">{{ t("store.clear") }}</AppButton>
      </div>
      <p v-else class="text-muted" data-test="store-hint">{{ t("store.hint") }}</p>

      <template v-if="searching">
        <form class="flex flex-wrap gap-sm" role="search" @submit.prevent="search">
          <TextInput
            v-model="query"
            data-test="store-search"
            class="min-w-0 flex-1 basis-[12rem]"
            name="store-search"
            autocomplete="postal-code"
            :aria-label="t('store.search')"
            :placeholder="t('store.search')"
          />
          <AppButton type="submit" variant="primary" data-test="store-search-submit" :disabled="busy || query.trim().length < 2">
            {{ t("store.searchButton") }}
          </AppButton>
          <AppButton v-if="changing" data-test="store-cancel" @click="cancel">{{ t("store.cancel") }}</AppButton>
        </form>
        <p v-if="results && results.length === 0" class="text-[13px] text-muted" data-test="store-none">
          {{ t("store.noResults") }}
        </p>
        <ul v-else-if="results" :aria-label="t('store.results')" class="flex flex-col">
          <li
            v-for="found in results"
            :key="found.id"
            data-test="store-result"
            class="flex items-center gap-sm border-b border-line py-sm last:border-b-0"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate font-medium">{{ found.name ?? storeAddress(found) }}</span>
              <span class="block truncate text-[13px] text-muted">{{ storeAddress(found) }}</span>
            </span>
            <AppButton
              data-test="store-pick"
              :disabled="busy"
              :aria-label="t('store.chooseStore', { name: found.name ?? storeAddress(found) })"
              @click="pick(found)"
            >
              {{ t("store.choose") }}
            </AppButton>
          </li>
        </ul>
      </template>
    </div>
  </Panel>
</template>
