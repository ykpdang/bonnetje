<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { getAppSettings, updateAppSettings } from "../../api/endpoints";
import type { AppSetting, AppSettingName, AppSettingsUpdate } from "../../api/types";
import { useAsync } from "../../composables/useAsync";
import { errorText } from "../../lib/apiErrors";
import AppButton from "../AppButton.vue";
import Banner from "../Banner.vue";
import Panel from "../Panel.vue";
import TextInput from "../TextInput.vue";

/** The settings of each group, in the order shown. */
const GROUPS: { key: string; names: AppSettingName[] }[] = [
  { key: "sync", names: ["sync_hour"] },
  { key: "login", names: ["auth_local", "session_days"] },
  { key: "notifications", names: ["notifications_enabled", "notifications_allow_private", "notifications_max_targets"] },
  {
    key: "ah",
    names: [
      "catalogue_enabled",
      "catalogue_interval_days",
      "catalogue_requests_per_day",
      "similar_requests_per_day",
      "assortment_requests_per_day",
    ],
  },
];

const { t } = useI18n();
const settings = useAsync(() => getAppSettings());

/** What the inputs show: a checkbox state, or the text of a number field. */
const draft = reactive<Record<string, boolean | string>>({});
const busy = ref(false);
const saved = ref(false);
const error = ref("");

const all = computed(() => settings.data.value?.settings ?? []);
const byName = computed(() => new Map(all.value.map((s) => [s.name, s])));

/** Show the loaded values in the inputs, or only those of `names`. */
function resetDraft(names?: AppSettingName[]) {
  for (const s of all.value) {
    if (names && !names.includes(s.name)) continue;
    draft[s.name] = typeof s.value === "boolean" ? s.value : String(s.value);
  }
}
// Only the first load fills the inputs; later answers must not overwrite edits.
watch(() => settings.data.value, () => resetDraft(), { once: true });

const isFlag = (s: AppSetting) => typeof s.default === "boolean";

/** A number is valid when it is a whole number in the range. */
function valid(s: AppSetting): boolean {
  if (isFlag(s)) return true;
  const text = String(draft[s.name] ?? "");
  if (!/^\d+$/.test(text)) return false;
  const n = Number(text);
  return (s.min === null || n >= s.min) && (s.max === null || n <= s.max);
}

/** True when an unlocked setting's input differs from its value in force. */
function changed(s: AppSetting): boolean {
  if (s.locked) return false;
  if (isFlag(s)) return draft[s.name] !== s.value;
  return !valid(s) || Number(draft[s.name]) !== s.value;
}

const anyInvalid = computed(() => all.value.some((s) => !s.locked && !valid(s)));
const canSave = computed(() => !busy.value && !anyInvalid.value && all.value.some(changed));

/** The text of a value: on or off for a switch, else the number. */
const shown = (value: number | boolean) =>
  typeof value === "boolean" ? t(value ? "admin.appSettings.on" : "admin.appSettings.off") : String(value);

/**
 * Send changes; on a failure show why. Afterwards the inputs of `names` (all when
 * left out) show the values in force.
 */
async function send(update: AppSettingsUpdate, names?: AppSettingName[]) {
  busy.value = true;
  saved.value = false;
  error.value = "";
  try {
    settings.data.value = await updateAppSettings(update);
    resetDraft(names);
    saved.value = true;
  } catch (e) {
    error.value = errorText(e);
    resetDraft(names);
  } finally {
    busy.value = false;
  }
}

function save() {
  const update: AppSettingsUpdate = {};
  for (const s of all.value.filter(changed)) {
    update[s.name] = isFlag(s) ? (draft[s.name] as boolean) : Number(draft[s.name]);
  }
  return send(update);
}

/** The hint for a number that is not valid, with its range. */
const rangeHint = (s: AppSetting) =>
  s.max === null
    ? t("admin.appSettings.invalidMin", { min: s.min ?? 0 })
    : t("admin.appSettings.invalid", { min: s.min ?? 0, max: s.max });

const useDefault = (s: AppSetting) => send({ [s.name]: null }, [s.name]);
</script>

<template>
  <Panel :title="t('admin.appSettings.title')">
    <Banner v-if="settings.error.value" tone="warning">{{ t("admin.loadError") }}</Banner>
    <form v-else-if="settings.data.value" data-test="app-settings" class="flex flex-col gap-lg" @submit.prevent="save" @input="saved = false" @change="saved = false">
      <p class="text-[14px] text-muted">{{ t("admin.appSettings.intro") }}</p>
      <Banner v-if="error" tone="warning" data-test="app-settings-error">{{ error }}</Banner>

      <section v-for="group in GROUPS" :key="group.key" class="flex flex-col gap-md">
        <h3 class="text-[14px] font-semibold">{{ t(`admin.appSettings.groups.${group.key}`) }}</h3>
        <template v-for="name in group.names" :key="name">
          <div
            v-if="byName.get(name)"
            :data-test="`app-setting-${name}`"
            class="flex flex-col gap-xs border-b border-line pb-md last:border-b-0 last:pb-0"
          >
            <label class="flex items-start gap-sm" :for="`app-setting-${name}`">
              <input
                v-if="isFlag(byName.get(name)!)"
                :id="`app-setting-${name}`"
                v-model="draft[name]"
                type="checkbox"
                class="mt-[5px] size-4 accent-[var(--color-accent)]"
                :data-test="`app-setting-input-${name}`"
                :disabled="byName.get(name)!.locked || busy"
              />
              <span class="flex flex-col">
                <span>{{ t(`admin.appSettings.fields.${name}.label`) }}</span>
                <span class="text-[13px] text-muted">{{ t(`admin.appSettings.fields.${name}.help`) }}</span>
              </span>
            </label>
            <TextInput
              v-if="!isFlag(byName.get(name)!)"
              :id="`app-setting-${name}`"
              v-model="draft[name] as string"
              type="number"
              inputmode="numeric"
              class="w-28"
              :min="byName.get(name)!.min ?? undefined"
              :max="byName.get(name)!.max ?? undefined"
              :data-test="`app-setting-input-${name}`"
              :disabled="byName.get(name)!.locked || busy"
              :aria-invalid="valid(byName.get(name)!) ? undefined : 'true'"
            />
            <p v-if="byName.get(name)!.locked" class="text-[13px] text-muted">
              {{ t("admin.appSettings.lockedBy", { env: byName.get(name)!.env, value: shown(byName.get(name)!.value) }) }}
            </p>
            <div v-else class="flex flex-wrap items-center gap-x-md gap-y-xs text-[13px] text-muted">
              <span>{{ t("admin.appSettings.defaultIs", { value: shown(byName.get(name)!.default) }) }}</span>
              <AppButton
                v-if="byName.get(name)!.saved !== null"
                :data-test="`app-setting-default-${name}`"
                :disabled="busy"
                @click="useDefault(byName.get(name)!)"
              >
                {{ t("admin.appSettings.useDefault") }}
              </AppButton>
            </div>
            <p v-if="!byName.get(name)!.locked && !valid(byName.get(name)!)" class="text-[13px] text-danger">
              {{ rangeHint(byName.get(name)!) }}
            </p>
          </div>
        </template>
      </section>

      <div class="flex flex-wrap items-center gap-md">
        <AppButton type="submit" variant="primary" data-test="app-settings-save" :disabled="!canSave">
          {{ t("admin.appSettings.save") }}
        </AppButton>
        <p v-if="saved" role="status" class="text-[13px] text-muted" data-test="app-settings-saved">
          {{ t("admin.appSettings.saved") }}
        </p>
      </div>
    </form>
  </Panel>
</template>
