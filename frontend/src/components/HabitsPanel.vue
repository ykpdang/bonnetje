<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { getHabits } from "../api/endpoints";
import type { HabitItem } from "../api/types";
import { useAsync } from "../composables/useAsync";
import { formatDay } from "../lib/format";
import { followUpText, hasHabits, rhythmText, rhythmWeeks, smallTripsText, stapleText } from "../lib/habits";
import Panel from "./Panel.vue";

/**
 * The shopping habits over the 12 months up to a day: staples to buy two of,
 * what is bought after a big shop, the weekly rhythm and small trips.
 * Its section has the id "habits", so links can point at it.
 */
const props = defineProps<{ scope: string; date: string }>();

const { t } = useI18n();

const habits = useAsync(() => getHabits(props.scope, props.date), [() => props.scope, () => props.date], "finished");

const productLink = (item: HabitItem): RouteLocationRaw | undefined =>
  item.webshop_id === null ? undefined : { path: `/products/${item.webshop_id}`, query: { scope: props.scope } };

const shown = computed(() => {
  const h = habits.data.value;
  if (!h) return null;
  return {
    window: t("habits.window", { from: formatDay(h.window_from), to: formatDay(h.window_to) }),
    any: hasHabits(h),
    staples: h.staples.map((s) => ({ key: s.key, text: stapleText(s, t), title: s.title, to: productLink(s) })),
    followUps: h.follow_ups && {
      text: followUpText(h.follow_ups, h, t),
      items: h.follow_ups.items.map((i) => ({ key: i.key, name: i.name, to: productLink(i) })),
    },
    rhythm: h.rhythm && rhythmText(h.rhythm, t),
    rhythmNote: h.rhythm && t("habits.rhythm.note", { weeks: rhythmWeeks(h.rhythm) }),
    small: h.small_trips && h.small_trips.trips > 0 ? smallTripsText(h.small_trips, h, t) : null,
  };
});
</script>

<template>
  <Panel id="habits" data-test="habits" :title="t('habits.title')" class="scroll-mt-lg">
    <p v-if="habits.error.value" class="text-muted">{{ t("habits.loadError") }}</p>
    <p v-else-if="!shown" role="status" class="text-muted">{{ t("habits.loading") }}</p>
    <p v-else-if="!shown.any" data-test="habits-empty" class="text-muted">{{ t("habits.empty") }}</p>
    <div v-else class="grid gap-x-xl gap-y-lg md:grid-cols-2">
      <section v-if="shown.staples.length" data-test="habits-staples" class="min-w-0">
        <h3 class="caps mb-xs text-muted">{{ t("habits.staples.title") }}</h3>
        <p class="font-semibold">{{ t("habits.staples.advice") }}</p>
        <ul>
          <li v-for="s in shown.staples" :key="s.key" class="border-b border-line py-sm last:border-b-0">
            <p>{{ s.text }}</p>
            <RouterLink v-if="s.to" :to="s.to" class="text-[13px] font-medium text-accent hover:underline">
              {{ t("habits.staples.product", { title: s.title }) }}
            </RouterLink>
          </li>
        </ul>
      </section>

      <section data-test="habits-follow-ups" class="min-w-0">
        <h3 class="caps mb-xs text-muted">{{ t("habits.followUps.title") }}</h3>
        <template v-if="shown.followUps">
          <p v-for="(line, i) in shown.followUps.text" :key="i" class="mb-xs">{{ line }}</p>
          <template v-if="shown.followUps.items.length">
            <p class="mt-sm">
              {{ t("habits.followUps.items") }}
              <template v-for="(item, i) in shown.followUps.items" :key="item.key">
                <RouterLink v-if="item.to" :to="item.to" class="font-medium text-accent hover:underline">{{ item.name }}</RouterLink>
                <span v-else>{{ item.name }}</span><span v-if="i < shown.followUps.items.length - 1">, </span>
              </template>
            </p>
            <p class="mt-xs font-semibold">{{ t("habits.followUps.advice") }}</p>
          </template>
          <p v-else class="mt-sm text-muted">{{ t("habits.followUps.noItems") }}</p>
        </template>
        <p v-else class="text-muted">{{ t("habits.followUps.tooFew") }}</p>
      </section>

      <section data-test="habits-rhythm" class="min-w-0">
        <h3 class="caps mb-xs text-muted">{{ t("habits.rhythm.title") }}</h3>
        <template v-if="shown.rhythm">
          <p v-for="(line, i) in shown.rhythm" :key="i" class="mb-xs">{{ line }}</p>
          <p class="text-[13px] text-muted">{{ shown.rhythmNote }}</p>
        </template>
        <p v-else class="text-muted">{{ t("habits.rhythm.tooFew") }}</p>
      </section>

      <section v-if="shown.small" data-test="habits-small" class="min-w-0">
        <h3 class="caps mb-xs text-muted">{{ t("habits.small.title") }}</h3>
        <p v-for="(line, i) in shown.small" :key="i" class="mb-xs">{{ line }}</p>
      </section>
    </div>
    <p v-if="shown" class="mt-md text-[13px] text-muted">{{ shown.window }}</p>
  </Panel>
</template>
