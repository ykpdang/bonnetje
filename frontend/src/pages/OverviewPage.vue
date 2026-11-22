<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import type { RouteLocationRaw } from "vue-router";
import { deleteOverviewLayout, getAhAccount, getOverviewLayout, putOverviewLayout } from "../api/endpoints";
import Banner from "../components/Banner.vue";
import EmptyState from "../components/EmptyState.vue";
import ExportLink from "../components/ExportLink.vue";
import PeriodPicker from "../components/PeriodPicker.vue";
import ScopeSwitcher from "../components/ScopeSwitcher.vue";
import OverviewEditor from "../components/overview/OverviewEditor.vue";
import OverviewWidget from "../components/overview/OverviewWidget.vue";
import { useAsync } from "../composables/useAsync";
import { provideOverviewData } from "../composables/useOverviewData";
import { periodQuery, useScope } from "../composables/useScope";
import { defaultLayout, isWide, readLayout, sameLayout, toSaved, type WidgetSetting } from "../lib/overviewLayout";

/**
 * The overview: the user's own choice of widgets, in their order, for the scope
 * and period in the URL. "Edit overview" shows a list to pick and order them;
 * the choice is saved for the user, so it is the same for every scope and device.
 */
const DAY_MS = 86_400_000;
const STALE_DAYS = 2;

const { t } = useI18n();
const { scope, period, resetOnNotFound } = useScope();

const { view, data, summaryState, stale } = provideOverviewData();
const account = useAsync(() => getAhAccount(), [], true);
resetOnNotFound(data.error);

const noReceipts = computed(() => summaryState.data.value?.receipt_count === 0);

// ---- sync notices ----

const notices = computed(() => {
  const a = account.data.value;
  if (!a) return [];
  const out: { tone: "info" | "warning"; text: string }[] = [];
  if (a.status === "needs_relink") {
    out.push({ tone: "warning", text: t("sync.needsRelink") });
  } else if (a.status === "ok") {
    if (a.last_sync_error) {
      out.push({ tone: "warning", text: t("sync.error", { error: a.last_sync_error }) });
    } else if (a.last_sync_warning) {
      out.push({ tone: "info", text: a.last_sync_warning });
    }
    if (a.last_sync_at) {
      const days = Math.floor((Date.now() - Date.parse(a.last_sync_at)) / DAY_MS);
      if (days > STALE_DAYS) out.push({ tone: "warning", text: t("sync.stale", { days }) });
    }
  }
  return out;
});

// ---- the user's layout ----

const savedLayout = useAsync(() => getOverviewLayout());
/** The layout saved in this visit; until then the one loaded, or the default when none could be read. */
const layout = ref<WidgetSetting[] | null>(null);
const layoutReady = computed(() => layout.value !== null || !savedLayout.loading.value);
/** The saved layout could not be loaded: the default is shown, and it must not be saved over the real one. */
const layoutFailed = computed(() => layout.value === null && savedLayout.error.value !== null);
const current = computed<WidgetSetting[]>(() => layout.value ?? readLayout(savedLayout.data.value));

/** The layout being edited, shown live below the list; null when not editing. */
const draft = ref<WidgetSetting[] | null>(null);
const saving = ref(false);
const saveError = ref<string | null>(null);
const notice = ref<string | null>(null);
/** Reset was pressed: saving the default layout then forgets the saved one, so later defaults apply. */
const resetPressed = ref(false);

const shownLayout = computed(() => draft.value ?? current.value);
const shownWidgets = computed(() => shownLayout.value.filter((w) => w.visible));

const editButton = ref<HTMLButtonElement | null>(null);

function startEditing() {
  draft.value = current.value.map((w) => ({ ...w }));
  saveError.value = null;
  notice.value = null;
  resetPressed.value = false;
}

/** Close the list and give the focus back to the button that opened it. */
async function stopEditing() {
  draft.value = null;
  await nextTick();
  editButton.value?.focus();
}

function cancelEditing() {
  saveError.value = null;
  notice.value = null;
  void stopEditing();
}

function resetDraft() {
  draft.value = defaultLayout();
  resetPressed.value = true;
  notice.value = t("overview.edit.resetDone");
}

async function saveDraft() {
  if (!draft.value || layoutFailed.value) return;
  saving.value = true;
  saveError.value = null;
  try {
    if (resetPressed.value && sameLayout(draft.value, defaultLayout())) {
      await deleteOverviewLayout();
      layout.value = defaultLayout();
    } else {
      layout.value = readLayout(await putOverviewLayout(toSaved(draft.value)));
    }
    notice.value = t("overview.edit.saved");
    void stopEditing();
  } catch {
    saveError.value = t("overview.edit.saveError");
  } finally {
    saving.value = false;
  }
}

/** The insights page, for the same scope and period. */
const insightsLink = computed<RouteLocationRaw>(() => ({
  path: "/insights",
  query: { scope: scope.value, ...periodQuery(period.value) },
}));
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("overview.title") }}</h1>

    <Banner v-for="n in notices" :key="n.text" :tone="n.tone">
      {{ n.text }}
      <RouterLink to="/settings" class="ml-sm underline">{{ t("sync.settings") }}</RouterLink>
    </Banner>

    <div class="flex flex-wrap items-center gap-md">
      <ScopeSwitcher />
      <PeriodPicker class="md:ml-auto" />
      <button
        v-if="view && layoutReady && !layoutFailed && !draft && !noReceipts"
        ref="editButton"
        type="button"
        data-test="edit-overview"
        class="rounded-base border border-line bg-raised px-md py-[7px] text-[13px] font-medium shadow-[var(--shadow-card)] hover:border-edge"
        @click="startEditing"
      >
        {{ t("overview.edit.open") }}
      </button>
    </div>

    <Banner v-if="data.error.value" tone="warning">{{ t("overview.loadError") }}</Banner>
    <p v-else-if="stale || (view && !layoutReady)" data-test="loading" role="status" class="text-muted">
      {{ t("overview.loading") }}
    </p>
    <Banner v-if="layoutFailed" tone="warning" data-test="layout-error">
      {{ t("overview.layoutError") }}
      <button type="button" data-test="layout-retry" class="ml-sm font-semibold underline" @click="savedLayout.reload()">
        {{ t("overview.layoutRetry") }}
      </button>
    </Banner>

    <EmptyState
      v-if="noReceipts"
      :title="
        account.data.value?.status === 'not_linked' ? t('overview.empty.notLinkedTitle') : t('overview.empty.noReceiptsTitle')
      "
      :body="account.data.value?.status === 'not_linked' ? t('overview.empty.notLinkedBody') : t('overview.empty.noReceiptsBody')"
      :action-label="t('overview.empty.action')"
      action-to="/settings"
    />

    <template v-else-if="view && layoutReady">
      <OverviewEditor
        v-if="draft"
        v-model="draft"
        :saving="saving"
        :error="saveError"
        :notice="notice"
        @save="saveDraft"
        @cancel="cancelEditing"
        @reset="resetDraft"
      />
      <!-- Always in the page, so a screen reader announces the text when it appears. -->
      <p v-else data-test="layout-notice" role="status" class="text-[13px] text-muted empty:hidden">{{ notice }}</p>

      <div
        data-test="content"
        class="grid items-start gap-[20px] transition-opacity md:grid-cols-2"
        :class="{ 'opacity-50': stale }"
        :aria-busy="stale ? 'true' : 'false'"
      >
        <OverviewWidget
          v-for="w in shownWidgets"
          :id="w.id"
          :key="w.id"
          :data-widget="w.id"
          :class="{ 'md:col-span-2': isWide(w.id) }"
          :scope="scope"
          :period="period"
        />
      </div>

      <div class="flex flex-wrap items-center gap-x-lg gap-y-sm">
        <ExportLink :scope="view.scope" :from="view.period.start" :to="view.period.end" />
        <RouterLink data-test="insights-link" :to="insightsLink" class="text-[13px] font-semibold text-accent hover:underline">
          {{ t("overview.insightsLink") }} <span aria-hidden="true">→</span>
        </RouterLink>
      </div>
    </template>
  </div>
</template>
