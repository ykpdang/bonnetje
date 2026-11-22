<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { getCatalogue, getDataQuality, putOverride } from "../api/endpoints";
import type { EstimatedProduct, UnparsedItem } from "../api/types";
import AppButton from "../components/AppButton.vue";
import Banner from "../components/Banner.vue";
import EstimatedBadge from "../components/EstimatedBadge.vue";
import ListRow from "../components/ListRow.vue";
import StatTile from "../components/StatTile.vue";
import QualitySection from "../components/quality/QualitySection.vue";
import { useAsync } from "../composables/useAsync";
import { useChange } from "../composables/useChange";
import { catalogueLine } from "../lib/catalogue";
import { formatDateTime, formatDay, formatEuro } from "../lib/format";

const { t } = useI18n();
const { failed, change } = useChange();

const quality = useAsync(() => getDataQuality(), [], "finished");
/** The catalogue line is a help only: without it the page works as before. */
const catalogue = useAsync(() => getCatalogue());
const catalogueStatus = computed(() => (catalogue.data.value ? catalogueLine(catalogue.data.value) : null));

const data = computed(() => quality.data.value);

const counts = computed(() => {
  const d = data.value;
  if (!d) return [];
  return [
    { key: "unparsed", n: d.unparsed.length },
    { key: "uncategorized", n: d.uncategorized.length },
    { key: "estimated", n: d.estimated.length },
    { key: "unreconciled", n: d.unreconciled.length },
    { key: "warnings", n: d.sync_warnings.length },
  ];
});

const pathText = (path: { name: string }[]) => path.map((n) => n.name).join(" › ");

function unparsedLabel(item: UnparsedItem): string {
  if (item.kind === "product") return t("quality.unparsed.product", { id: item.ah_id });
  return item.purchased_at
    ? t("quality.unparsed.receipt", { date: formatDateTime(item.purchased_at) })
    : t("quality.unparsed.receiptNoDate", { id: item.ah_id });
}

/** The fix dialog on Categories for a product. */
const fixLink = (hqId: number) => ({ path: "/categories", query: { fix: String(hqId) } });

/** Keep the estimated category as the user's own fix, so it is no longer an estimate. */
async function accept(product: EstimatedProduct) {
  const leaf = product.path.at(-1);
  if (!leaf) return;
  await change(() => putOverride(product.hq_id, { taxonomy_id: leaf.id }), [quality.reload]);
}
</script>

<template>
  <div class="flex flex-col gap-lg">
    <div class="flex flex-col gap-xs">
      <h1 class="text-[22px] font-bold">{{ t("routes.data") }}</h1>
      <p class="text-muted">{{ t("quality.intro") }}</p>
    </div>
    <Banner v-if="quality.error.value" tone="warning" data-test="load-error">{{ t("quality.loadError") }}</Banner>
    <Banner v-if="failed" tone="warning" data-test="save-error">{{ t("quality.saveError") }}</Banner>

    <template v-if="data">
      <div data-test="counts" class="card grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5">
        <StatTile
          v-for="c in counts"
          :key="c.key"
          :data-test="`count-${c.key}`"
          :label="t(`quality.counts.${c.key}`)"
          :value="String(c.n)"
        />
      </div>
      <p v-if="catalogueStatus" data-test="catalogue-status" class="text-[13px] text-muted">
        <span class="font-semibold">{{ t("quality.catalogueTitle") }}.</span> {{ catalogueStatus }}
      </p>

      <QualitySection
        data-test="section-unparsed"
        :title="t('quality.unparsed.title')"
        :count="data.unparsed.length"
        :help="t('quality.unparsed.help')"
        :empty="t('quality.unparsed.empty')"
      >
        <ul class="flex flex-col">
          <li
            v-for="item in data.unparsed"
            :key="item.id"
            data-test="unparsed-row"
            class="flex flex-col gap-xs border-b border-line py-sm last:border-b-0"
          >
            <span class="font-medium">{{ unparsedLabel(item) }}</span>
            <dl class="grid grid-cols-[auto_1fr] gap-x-md text-[13px]">
              <template v-if="item.format">
                <dt class="text-muted">{{ t("quality.unparsed.format") }}</dt>
                <dd class="min-w-0 break-words font-mono">{{ item.format }}</dd>
              </template>
              <template v-if="item.field">
                <dt class="text-muted">{{ t("quality.unparsed.field") }}</dt>
                <dd class="min-w-0 break-words font-mono">{{ item.field }}</dd>
              </template>
              <template v-if="item.error">
                <dt class="text-muted">{{ t("quality.unparsed.error") }}</dt>
                <dd class="min-w-0 break-words">{{ item.error }}</dd>
              </template>
              <dt class="text-muted">{{ t("quality.unparsed.found") }}</dt>
              <dd>{{ formatDateTime(item.found_at) }}</dd>
            </dl>
          </li>
        </ul>
      </QualitySection>

      <QualitySection
        data-test="section-uncategorized"
        :title="t('quality.uncategorized.title')"
        :count="data.uncategorized.length"
        :help="t('quality.uncategorized.help')"
        :empty="t('quality.uncategorized.empty')"
      >
        <div
          v-for="p in data.uncategorized"
          :key="p.hq_id"
          data-test="uncategorized-row"
          class="flex items-center gap-sm"
        >
          <div class="min-w-0 flex-1">
            <ListRow
              :label="p.title ?? p.name"
              :sublabel="
                p.suggestion
                  ? t('quality.uncategorized.suggested', { path: pathText(p.suggestion.path) })
                  : t(p.reason === 'unresolved' ? 'quality.uncategorized.unresolved' : 'quality.uncategorized.noCategory')
              "
              :value="formatEuro(p.spent_cents)"
            />
          </div>
          <AppButton
            data-test="fix"
            :to="fixLink(p.hq_id)"
            :aria-label="t('quality.uncategorized.fixLabel', { name: p.title ?? p.name })"
          >
            {{ t("quality.uncategorized.fix") }}
          </AppButton>
        </div>
      </QualitySection>

      <QualitySection
        data-test="section-estimated"
        :title="t('quality.estimated.title')"
        :count="data.estimated.length"
        :help="t('quality.estimated.help')"
        :empty="t('quality.estimated.empty')"
      >
        <div
          v-for="p in data.estimated"
          :key="p.hq_id"
          data-test="estimated-row"
          class="flex flex-wrap items-center gap-x-sm border-b border-line py-xs last:border-b-0 sm:flex-nowrap"
        >
          <div class="min-w-0 flex-1 basis-full sm:basis-auto [&>div]:border-b-0">
            <ListRow
              :label="p.title"
              :sublabel="
                p.source_title
                  ? `${pathText(p.path)} · ${t('quality.estimated.from', { title: p.source_title })}`
                  : pathText(p.path)
              "
              :value="formatEuro(p.spent_cents)"
            />
          </div>
          <EstimatedBadge :from="p.source_title" />
          <div class="ml-auto flex shrink-0 gap-sm">
            <AppButton
              data-test="accept"
              variant="primary"
              :disabled="p.path.length === 0"
              :aria-label="t('quality.estimated.acceptLabel', { path: pathText(p.path), name: p.title })"
              @click="accept(p)"
            >
              {{ t("quality.estimated.accept") }}
            </AppButton>
            <AppButton
              data-test="change"
              :to="fixLink(p.hq_id)"
              :aria-label="t('quality.estimated.changeLabel', { name: p.title })"
            >
              {{ t("quality.estimated.change") }}
            </AppButton>
          </div>
        </div>
      </QualitySection>

      <QualitySection
        data-test="section-unreconciled"
        :title="t('quality.unreconciled.title')"
        :count="data.unreconciled.length"
        :help="t('quality.unreconciled.help')"
        :empty="t('quality.unreconciled.empty')"
      >
        <ListRow
          v-for="r in data.unreconciled"
          :key="r.id"
          data-test="unreconciled-row"
          :to="`/receipts/${r.id}`"
          :label="t('quality.unreconciled.receipt', { date: formatDay(r.purchased_at) })"
          :sublabel="r.store ?? undefined"
          :value="t('quality.unreconciled.diff', { amount: formatEuro(Math.abs(r.diff_cents)) })"
        />
      </QualitySection>

      <QualitySection
        data-test="section-warnings"
        :title="t('quality.warnings.title')"
        :count="data.sync_warnings.length"
        :help="t('quality.warnings.help')"
        :empty="t('quality.warnings.empty')"
      >
        <ul class="flex list-disc flex-col gap-xs pl-xl">
          <li v-for="(note, i) in data.sync_warnings" :key="i" data-test="warning-row" class="break-words">
            {{ note }}
          </li>
        </ul>
      </QualitySection>
      <p data-test="last-sync" class="text-[13px] text-muted">
        {{
          data.last_sync_at
            ? t("quality.warnings.lastSync", { date: formatDateTime(data.last_sync_at) })
            : t("quality.warnings.never")
        }}
      </p>
    </template>
  </div>
</template>
