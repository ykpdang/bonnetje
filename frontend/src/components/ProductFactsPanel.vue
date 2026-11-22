<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import type { Nutrient, ProductFacts } from "../api/types";
import Panel from "./Panel.vue";

/** AH's nutrition table, ingredients, allergens and other facts about a product. */
const props = defineProps<{ facts: ProductFacts }>();

const { t, te } = useI18n();

/** Ingredients longer than this are cut to a few lines until "Show more". */
const LONG_INGREDIENTS = 160;

const showAll = ref(false);
const longIngredients = computed(() => (props.facts.ingredients?.length ?? 0) > LONG_INGREDIENTS);

/** The English name of a known nutrient, else AH's own name. */
function nutrientName(n: Nutrient): string {
  const key = `productFacts.nutrients.${n.code}`;
  return n.code && te(key) ? t(key) : n.name;
}

/** "of which" rows are indented under the row above them. */
const isSub = (n: Nutrient) => ["FASAT", "X_FUNS", "SUGAR-"].includes(n.code ?? "") || n.name.startsWith("waarvan");

const netContents = computed(() =>
  props.facts.net_contents.map((c) =>
    c.unit === "piece" ? t("productFacts.pieces", { n: c.amount }, c.amount) : `${c.amount} ${c.unit}`,
  ),
);

const details = computed(() =>
  [
    { key: "netContents", value: netContents.value.join(", ") },
    { key: "storage", value: props.facts.storage.join(" ") },
    { key: "origin", value: props.facts.origin.join(", ") },
    { key: "ean", value: props.facts.gtin ?? "" },
  ].filter((d) => d.value),
);

const hasAllergens = computed(
  () => props.facts.allergens_contains.length > 0 || props.facts.allergens_may_contain.length > 0,
);

const visible = computed(
  () => props.facts.nutrients.length > 0 || !!props.facts.ingredients || hasAllergens.value || details.value.length > 0,
);

const sectionTitle = "caps mb-sm text-muted";
</script>

<template>
  <Panel v-if="visible" :title="t('productFacts.details')" data-test="product-facts">
    <div class="grid gap-xl md:grid-cols-2">
      <section v-if="facts.nutrients.length" data-test="nutrition">
        <h3 :class="sectionTitle">
          {{ facts.nutrition_basis ? t("productFacts.nutritionPer", { basis: facts.nutrition_basis }) : t("productFacts.nutrition") }}
        </h3>
        <table class="w-full text-[14px]">
          <thead class="sr-only">
            <tr>
              <th scope="col">{{ t("productFacts.nutrient") }}</th>
              <th scope="col">{{ t("productFacts.amount") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(n, i) in facts.nutrients" :key="i" class="border-b border-line last:border-b-0">
              <th scope="row" class="py-[6px] text-left font-normal" :class="{ 'pl-md text-muted': isSub(n) }">
                {{ nutrientName(n) }}
              </th>
              <td class="py-[6px] text-right font-medium tabular-nums">{{ n.value }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <div class="flex flex-col gap-lg">
        <section v-if="facts.ingredients" data-test="ingredients">
          <h3 :class="sectionTitle">{{ t("productFacts.ingredients") }}</h3>
          <p
            id="product-ingredients"
            class="whitespace-pre-line text-[14px]"
            :class="{ 'line-clamp-3': longIngredients && !showAll }"
          >{{ facts.ingredients }}</p>
          <button
            v-if="longIngredients"
            type="button"
            data-test="ingredients-toggle"
            class="mt-xs text-[13px] font-semibold text-accent hover:underline"
            aria-controls="product-ingredients"
            :aria-expanded="showAll"
            @click="showAll = !showAll"
          >
            {{ showAll ? t("productFacts.showLess") : t("productFacts.showMore") }}
          </button>
        </section>

        <section v-if="hasAllergens" data-test="allergens">
          <h3 :class="sectionTitle">{{ t("productFacts.allergens") }}</h3>
          <p v-if="facts.allergens_contains.length" class="text-[14px]">
            {{ t("productFacts.contains", { list: facts.allergens_contains.join(", ") }) }}
          </p>
          <p v-if="facts.allergens_may_contain.length" class="text-[14px] text-muted">
            {{ t("productFacts.mayContain", { list: facts.allergens_may_contain.join(", ") }) }}
          </p>
        </section>

        <dl v-if="details.length" data-test="product-details" class="grid grid-cols-[auto_1fr] gap-x-lg gap-y-xs text-[14px]">
          <template v-for="d in details" :key="d.key">
            <dt class="text-muted">{{ t(`productFacts.${d.key}`) }}</dt>
            <dd class="min-w-0 break-words" :data-test="`detail-${d.key}`">{{ d.value }}</dd>
          </template>
        </dl>
      </div>
    </div>
  </Panel>
</template>
