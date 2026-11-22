<script setup lang="ts">
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import type { OfferedProduct } from "../../api/types";
import NutriScore from "./NutriScore.vue";

/**
 * One product of the alternatives: picture, name as a link, details and a value
 * on the right. The name links to the product's own page.
 */
defineProps<{
  product: OfferedProduct;
  /** Our product page. */
  to: RouteLocationRaw;
  details: string;
  value?: string;
  /** The value is good news, such as a saving. */
  good?: boolean;
  known?: boolean;
  /** The viewer's store does not carry it. */
  elsewhere?: boolean;
  showScore?: boolean;
  small?: boolean;
}>();

const { t } = useI18n();
</script>

<template>
  <div class="flex min-w-0 items-center gap-md">
    <img
      v-if="product.image_url"
      :src="product.image_url"
      alt=""
      loading="lazy"
      class="shrink-0 rounded-base bg-white object-contain p-[2px]"
      :class="small ? 'size-8' : 'size-10'"
    />
    <span v-else class="shrink-0 rounded-base bg-surface" :class="small ? 'size-8' : 'size-10'" aria-hidden="true" />
    <span class="min-w-0 flex-1">
      <span class="flex min-w-0 flex-wrap items-center gap-x-sm gap-y-xs">
        <RouterLink :to="to" class="min-w-0 truncate font-medium hover:text-accent hover:underline" data-test="product-link">
          {{ product.title }}
        </RouterLink>
        <NutriScore v-if="showScore && product.nutri_score" :grade="product.nutri_score" />
        <span
          v-if="known"
          class="rounded-full bg-accent-soft px-sm text-[12px] font-semibold text-accent-strong"
          data-test="known"
        >{{ t("savings.known") }}</span>
        <span
          v-if="elsewhere"
          class="rounded-full border border-line px-sm text-[12px] text-muted"
          data-test="not-in-store"
        >{{ t("store.notInStoreShort") }}</span>
      </span>
      <span class="block truncate text-[13px] text-muted" :title="details">{{ details }}</span>
    </span>
    <span v-if="value" class="shrink-0 text-right text-[14px] font-semibold tabular-nums" :class="good ? 'text-down' : ''">
      {{ value }}
    </span>
  </div>
</template>
