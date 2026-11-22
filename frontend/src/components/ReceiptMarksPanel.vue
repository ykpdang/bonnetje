<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { getTags, updateReceipt } from "../api/endpoints";
import type { ReceiptMarks } from "../api/types";
import { useAsync } from "../composables/useAsync";
import AppButton from "./AppButton.vue";
import Panel from "./Panel.vue";
import TagChip from "./TagChip.vue";
import TextInput from "./TextInput.vue";

/** The most tags a receipt can have, as the API allows. */
const MAX_TAGS = 10;
const MAX_LENGTH = 40;

/**
 * A receipt's tags and whether it counts in the statistics.
 *
 * The owner edits both; a household member only sees them. The tag field suggests the
 * owner's earlier tags.
 */
const props = defineProps<{ receiptId: number; tags: string[]; excluded: boolean; editable: boolean }>();
const emit = defineEmits<{ changed: [marks: ReceiptMarks] }>();

const { t } = useI18n();

const draft = ref("");
const saving = ref(false);
const failed = ref(false);
const own = useAsync(async () => (props.editable ? getTags("me") : []), [() => props.editable]);
/** The owner's earlier tags that the receipt does not have yet. */
const suggestions = computed(() => {
  const have = new Set(props.tags.map((x) => x.toLowerCase()));
  return (own.data.value ?? []).map((x) => x.tag).filter((x) => !have.has(x.toLowerCase()));
});
const full = computed(() => props.tags.length >= MAX_TAGS);
const listId = computed(() => `tag-suggestions-${props.receiptId}`);

async function save(patch: { tags?: string[]; excluded?: boolean }) {
  saving.value = true;
  failed.value = false;
  try {
    emit("changed", await updateReceipt(props.receiptId, patch));
    return true;
  } catch {
    failed.value = true;
    return false;
  } finally {
    saving.value = false;
  }
}

async function addTag() {
  const tag = draft.value.trim().split(/\s+/).join(" ");
  if (!tag || full.value) return;
  if (await save({ tags: [...props.tags, tag] })) {
    draft.value = "";
    own.reload();
  }
}

async function removeTag(tag: string) {
  if (await save({ tags: props.tags.filter((x) => x !== tag) })) own.reload();
}

/** Save the toggle; a failed save puts the box back to what the receipt has. */
async function toggleExcluded(box: HTMLInputElement) {
  if (!(await save({ excluded: box.checked }))) box.checked = props.excluded;
}
</script>

<template>
  <Panel data-test="receipt-marks" :title="t('receipt.marks')">
    <div class="flex flex-col gap-md">
      <div class="flex flex-col gap-xs">
        <span class="text-[13px] text-muted">{{ t("receipt.tags") }}</span>
        <div class="flex flex-wrap items-center gap-xs">
          <TagChip v-for="tag in tags" :key="tag" data-test="tag-chip">
            {{ tag }}
            <button
              v-if="editable"
              type="button"
              data-test="remove-tag"
              class="-mr-[4px] min-h-[24px] px-[4px] text-muted hover:text-fg focus-visible:outline-offset-[-2px] disabled:opacity-50"
              :disabled="saving"
              :aria-label="t('receipt.removeTag', { tag })"
              @click="removeTag(tag)"
            >
              ×
            </button>
          </TagChip>
          <span v-if="tags.length === 0" class="text-[13px] text-muted">{{ t("receipt.noTags") }}</span>
        </div>
      </div>

      <form v-if="editable" data-test="add-tag" class="flex flex-wrap items-center gap-sm" @submit.prevent="addTag">
        <TextInput
          v-model="draft"
          data-test="tag-input"
          class="w-[16rem] max-w-full"
          :maxlength="MAX_LENGTH"
          :list="listId"
          :disabled="full"
          :placeholder="t('receipt.addTagHint')"
          :aria-label="t('receipt.addTag')"
        />
        <datalist :id="listId">
          <option v-for="tag in suggestions" :key="tag" :value="tag" />
        </datalist>
        <AppButton type="submit" data-test="add-tag-button" :disabled="saving || full || !draft.trim()">
          {{ t("receipt.add") }}
        </AppButton>
        <p v-if="full" class="w-full text-[13px] text-muted">{{ t("receipt.tooManyTags", { n: MAX_TAGS }) }}</p>
      </form>

      <label v-if="editable" class="flex items-start gap-sm">
        <input
          type="checkbox"
          data-test="exclude-toggle"
          class="mt-[4px]"
          :checked="excluded"
          :disabled="saving"
          @change="toggleExcluded($event.target as HTMLInputElement)"
        />
        <span>
          <span class="block font-medium">{{ t("receipt.exclude") }}</span>
          <span class="block text-[13px] text-muted">{{ t("receipt.excludeHint") }}</span>
        </span>
      </label>
      <p v-else data-test="owner-only" class="text-[13px] text-muted">{{ t("receipt.ownerOnly") }}</p>

      <p v-if="failed" data-test="save-error" role="alert" class="text-sm text-warn">{{ t("receipt.saveError") }}</p>
    </div>
  </Panel>
</template>
