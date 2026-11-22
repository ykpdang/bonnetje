<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "reka-ui";
import {
  addGroupMember,
  createGroup,
  deleteGroup,
  deleteOverride,
  getCategorySuggestions,
  getGroups,
  getLines,
  getOverrides,
  getTaxonomy,
  putOverride,
  removeGroupMember,
  updateGroup,
} from "../api/endpoints";
import type { Group, Line, TaxonomyNode } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppDialog from "../components/AppDialog.vue";
import Banner from "../components/Banner.vue";
import EmptyState from "../components/EmptyState.vue";
import EstimatedBadge from "../components/EstimatedBadge.vue";
import ListRow from "../components/ListRow.vue";
import Panel from "../components/Panel.vue";
import TextInput from "../components/TextInput.vue";
import { useAsync } from "../composables/useAsync";
import { useChange } from "../composables/useChange";
import { useMe } from "../composables/useMe";
import { householdScope } from "../composables/useScope";
import { groupColor, pickerColor } from "../lib/colors";
import { formatEuro } from "../lib/format";
import { todayAmsterdam } from "../lib/periods";
import { GROUP_COLORS } from "../theme/palette";
import ColorChoice from "../components/ColorChoice.vue";

const FIRST_DAY = "2000-01-01";
const MAX_MATCHES = 50;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { fetch: fetchMe } = useMe();
const { failed, change } = useChange();

const taxonomy = useAsync(() => getTaxonomy());
const groups = useAsync(() => getGroups());
const overrides = useAsync(() => getOverrides());

/**
 * All lines the user sees: their own and those of their households. A product
 * fix applies to every view, so unknown products of household members count.
 */
async function loadLines(): Promise<Line[]> {
  const me = await fetchMe();
  const scopes = ["me", ...me.households.map((h) => householdScope(h.id))];
  const today = todayAmsterdam();
  const all = await Promise.all(scopes.map((s) => getLines(s, FIRST_DAY, today)));
  return [...new Map(all.flat().map((l) => [l.id, l])).values()];
}

const lines = useAsync(loadLines, [], true);

const loadFailed = computed(() => !!(taxonomy.error.value || groups.error.value));
const loaded = computed(() => !!(taxonomy.data.value && groups.data.value));
/** The fix panel also names groups and categories, so it needs those too. */
const fixFailed = computed(
  () => loadFailed.value || !!(overrides.error.value || lines.error.value),
);
const fixLoaded = computed(() => loaded.value && !!(overrides.data.value && lines.data.value));

// ---- groups ----

const groupList = computed(() => groups.data.value ?? []);
const groupById = computed(() => new Map(groupList.value.map((g) => [g.id, g])));

const newName = ref("");
const newColor = ref(GROUP_COLORS[0]);

async function submitCreate() {
  const name = newName.value.trim();
  if (!name) return;
  if (!(await change(() => createGroup(name, newColor.value), [groups.reload]))) return;
  newName.value = "";
  newColor.value = GROUP_COLORS[groupList.value.length % GROUP_COLORS.length];
}

const editing = ref<Group | null>(null);
const editName = ref("");
const editColor = ref(GROUP_COLORS[0]);
const editOpen = computed({
  get: () => editing.value !== null,
  set: (open) => {
    if (!open) editing.value = null;
  },
});

function startEdit(group: Group) {
  editing.value = group;
  editName.value = group.name;
  editColor.value = pickerColor(group.color);
}

async function submitEdit() {
  const group = editing.value;
  const name = editName.value.trim();
  if (!group || !name) return;
  editing.value = null;
  await change(() => updateGroup(group.id, { name, color: editColor.value }), [groups.reload]);
}

const deleting = ref<Group | null>(null);
const deleteOpen = computed({
  get: () => deleting.value !== null,
  set: (open) => {
    if (!open) deleting.value = null;
  },
});

async function confirmDelete() {
  const group = deleting.value;
  if (!group) return;
  deleting.value = null;
  await change(
    () => deleteGroup(group.id),
    [groups.reload, taxonomy.reload, overrides.reload, lines.reload],
  );
}

// ---- the AH category tree ----

const nodeById = computed(() => new Map((taxonomy.data.value ?? []).map((n) => [n.id, n])));

const children = computed(() => {
  const map = new Map<number | null, TaxonomyNode[]>();
  for (const n of taxonomy.data.value ?? []) {
    const parent = n.parent_id !== null && nodeById.value.has(n.parent_id) ? n.parent_id : null;
    map.set(parent, [...(map.get(parent) ?? []), n]);
  }
  for (const list of map.values()) list.sort((a, b) => a.name.localeCompare(b.name, "nl"));
  return map;
});

const expanded = ref(new Set<number>());

function toggle(id: number) {
  const next = new Set(expanded.value);
  if (!next.delete(id)) next.add(id);
  expanded.value = next;
}

interface TreeRow {
  node: TaxonomyNode;
  depth: number;
  hasChildren: boolean;
}

/** The visible nodes in order. Only the top level shows until a node is expanded. */
const rows = computed(() => {
  const out: TreeRow[] = [];
  const walk = (parent: number | null, depth: number) => {
    for (const node of children.value.get(parent) ?? []) {
      const hasChildren = (children.value.get(node.id) ?? []).length > 0;
      out.push({ node, depth, hasChildren });
      if (hasChildren && expanded.value.has(node.id)) walk(node.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
});

/** The path of a node, top level first, for example "Zuivel › Kaas". */
function pathText(id: number): string {
  const names: string[] = [];
  let node = nodeById.value.get(id);
  while (node) {
    names.unshift(node.name);
    node = node.parent_id === null ? undefined : nodeById.value.get(node.parent_id);
  }
  return names.join(" › ");
}

const groupOfNode = (node: TaxonomyNode) =>
  node.group_id ? (groupById.value.get(node.group_id) ?? null) : null;

/** The group of the nearest grouped ancestor, which decides the group of products below this node. */
function inheritedGroup(node: TaxonomyNode): Group | null {
  const seen = new Set([node.id]);
  let parent = node.parent_id === null ? undefined : nodeById.value.get(node.parent_id);
  while (parent && !seen.has(parent.id)) {
    seen.add(parent.id);
    const group = groupOfNode(parent);
    if (group) return group;
    parent = parent.parent_id === null ? undefined : nodeById.value.get(parent.parent_id);
  }
  return null;
}

const addToGroup = (node: TaxonomyNode, group: Group) =>
  change(() => addGroupMember(group.id, node.id), [taxonomy.reload, groups.reload]);

const removeFromGroup = (node: TaxonomyNode) => {
  const group = groupOfNode(node);
  if (group) return change(() => removeGroupMember(group.id, node.id), [taxonomy.reload, groups.reload]);
};

// ---- products to fix ----

interface FixRow {
  hqId: number;
  name: string;
  totalCents: number;
}

/** Unknown lines, one row per product, biggest spend first. */
const fixRows = computed<FixRow[]>(() => {
  const byHq = new Map<number, FixRow>();
  for (const line of lines.data.value ?? []) {
    if (line.group.kind !== "unknown") continue;
    const row = byHq.get(line.hq_id) ?? { hqId: line.hq_id, name: line.name, totalCents: 0 };
    row.totalCents += line.net_cents;
    byHq.set(line.hq_id, row);
  }
  return [...byHq.values()].sort((a, b) => b.totalCents - a.totalCents || a.hqId - b.hqId);
});

/** The receipt text of a product, from any of its lines. */
const nameByHq = computed(() => {
  const map = new Map<number, string>();
  for (const line of lines.data.value ?? []) if (!map.has(line.hq_id)) map.set(line.hq_id, line.name);
  return map;
});

const fixing = ref<FixRow | null>(null);
const search = ref("");
const fixOpen = computed({
  get: () => fixing.value !== null,
  set: (open) => {
    if (!open) fixing.value = null;
  },
});

function startFix(row: FixRow) {
  fixing.value = row;
  search.value = "";
}

const matches = computed(() => {
  const q = search.value.trim().toLowerCase();
  if (!q) return [];
  return (taxonomy.data.value ?? [])
    .map((n) => ({ id: n.id, path: pathText(n.id) }))
    .filter((m) => m.path.toLowerCase().includes(q))
    .sort((a, b) => a.path.localeCompare(b.path, "nl"))
    .slice(0, MAX_MATCHES);
});

/**
 * Open the fix for the product in the `fix` query key (an hq id), as the Products
 * tab and receipts link to it, then drop the key so closing does not reopen it.
 */
watch(
  [fixLoaded, () => route.query.fix],
  ([ready, raw]) => {
    const hqId = Number(Array.isArray(raw) ? raw[0] : raw);
    if (!ready || !Number.isInteger(hqId) || raw == null) return;
    const name = nameByHq.value.get(hqId);
    const row = fixRows.value.find((r) => r.hqId === hqId) ?? (name ? { hqId, name, totalCents: 0 } : null);
    if (row) startFix(row);
    const { fix: _fix, ...rest } = route.query;
    void router.replace({ query: rest });
  },
  { immediate: true },
);

/** A category's products on the Products tab. */
const categoryProducts = (id: number) => ({ path: "/products", query: { taxonomy: String(id) } });
const groupProducts = (id: string) => ({ path: "/products", query: { group: `group:${id}` } });

async function fix(target: { group_id: string } | { taxonomy_id: number }) {
  const row = fixing.value;
  if (!row) return;
  fixing.value = null;
  await change(() => putOverride(row.hqId, target), [overrides.reload, lines.reload]);
}

const overrideRows = computed(() =>
  (overrides.data.value ?? []).map((o) => {
    const group = o.group_id ? groupById.value.get(o.group_id) : undefined;
    return {
      hqId: o.hq_id,
      name: nameByHq.value.get(o.hq_id) ?? t("categories.unknownProduct", { id: o.hq_id }),
      target: group ? group.name : o.taxonomy_id !== null ? pathText(o.taxonomy_id) : "",
      color: group ? groupColor(group.color) : undefined,
    };
  }),
);

const removeOverride = (hqId: number) =>
  change(() => deleteOverride(hqId), [overrides.reload, lines.reload]);

// ---- estimated categories and suggestions ----

/** Suggestions are a help only: without them the fix dialog works as before. */
const suggestions = useAsync(() => getCategorySuggestions());

const suggestionByHq = computed(
  () => new Map((suggestions.data.value ?? []).map((s) => [s.hq_id, s])),
);

const fixSuggestion = computed(() => (fixing.value ? suggestionByHq.value.get(fixing.value.hqId) : undefined));

interface EstimatedRow extends FixRow {
  path: string;
}

/** Products whose category is estimated and not fixed, one row per product, biggest spend first. */
const estimatedRows = computed<EstimatedRow[]>(() => {
  const byHq = new Map<number, EstimatedRow>();
  for (const line of lines.data.value ?? []) {
    if (!line.category_estimated) continue;
    const row = byHq.get(line.hq_id) ?? {
      hqId: line.hq_id,
      name: line.title ?? line.name,
      totalCents: 0,
      path: line.category_path.map((n) => n.name).join(" › "),
    };
    row.totalCents += line.net_cents;
    byHq.set(line.hq_id, row);
  }
  return [...byHq.values()].sort((a, b) => b.totalCents - a.totalCents || a.hqId - b.hqId);
});

const menuClass =
  "z-50 min-w-48 rounded-card bg-raised p-xs text-fg shadow-[var(--shadow-card),0_8px_24px_rgba(0,0,0,0.14)]";
const itemClass =
  "flex cursor-pointer items-center gap-sm rounded-base px-md py-sm outline-none data-[highlighted]:bg-surface";
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.categories") }}</h1>
    <Banner v-if="loadFailed" tone="warning">{{ t("categories.loadError") }}</Banner>
    <Banner v-if="failed" tone="warning">{{ t("categories.saveError") }}</Banner>

    <template v-if="loaded">
      <!-- Groups -->
      <Panel :title="t('categories.groups')">
        <form data-test="create-group" class="flex flex-col gap-md" @submit.prevent="submitCreate">
          <div class="flex flex-wrap items-end gap-sm">
            <label class="flex min-w-0 flex-1 flex-col gap-xs">
              <span class="text-[13px] text-muted">{{ t("categories.name") }}</span>
              <TextInput v-model="newName" name="group-name" type="text" required />
            </label>
            <AppButton type="submit" variant="primary">{{ t("categories.create") }}</AppButton>
          </div>
          <ColorChoice v-model="newColor" name="group-color" />
        </form>

        <p v-if="groupList.length === 0" class="mt-lg text-muted">{{ t("categories.groupsEmpty") }}</p>
        <div v-else class="mt-md">
          <div
            v-for="group in groupList"
            :key="group.id"
            data-test="group"
            class="flex items-center gap-sm border-b border-line py-sm last:border-b-0"
          >
            <span
              class="size-2.5 shrink-0 rounded-full"
              :style="{ backgroundColor: groupColor(group.color) }"
              aria-hidden="true"
            />
            <RouterLink
              data-test="group-products"
              :to="groupProducts(group.id)"
              class="min-w-0 flex-1 truncate font-medium hover:text-accent hover:underline"
              :title="group.name"
            >
              {{ group.name }}
            </RouterLink>
            <AppButton
              data-test="edit-group"
              :aria-label="t('categories.editGroup', { name: group.name })"
              @click="startEdit(group)"
            >
              {{ t("categories.rename") }}
            </AppButton>
            <AppButton
              data-test="delete-group"
              :aria-label="t('categories.deleteGroup', { name: group.name })"
              @click="deleting = group"
            >
              {{ t("categories.delete") }}
            </AppButton>
          </div>
        </div>
      </Panel>

      <!-- The AH category tree -->
      <Panel :title="t('categories.tree')">
        <p class="mb-md text-[13px] text-muted">{{ t("categories.treeHelp") }}</p>
        <p v-if="rows.length === 0" class="text-muted">{{ t("categories.treeEmpty") }}</p>
        <ul v-else class="flex flex-col">
          <li
            v-for="row in rows"
            :key="row.node.id"
            data-test="node"
            class="flex min-w-0 items-center gap-sm border-b border-line py-xs last:border-b-0"
            :style="{ paddingLeft: `${row.depth * 20}px` }"
          >
            <button
              v-if="row.hasChildren"
              type="button"
              data-test="node-toggle"
              class="flex size-8 shrink-0 items-center justify-center rounded-base hover:text-accent"
              :aria-expanded="expanded.has(row.node.id)"
              :aria-label="
                t(expanded.has(row.node.id) ? 'categories.collapse' : 'categories.expand', {
                  name: row.node.name,
                })
              "
              @click="toggle(row.node.id)"
            >
              <span aria-hidden="true">{{ expanded.has(row.node.id) ? "▾" : "▸" }}</span>
            </button>
            <span v-else class="size-8 shrink-0" aria-hidden="true" />

            <span class="min-w-0 flex-1 truncate">
              <RouterLink
                data-test="node-name"
                :to="categoryProducts(row.node.id)"
                class="hover:text-accent hover:underline"
                :title="row.node.name"
              >{{ row.node.name }}</RouterLink>
            </span>

            <span
              v-if="groupOfNode(row.node)"
              data-test="node-badge"
              class="max-w-32 shrink-0 truncate rounded-full border-2 px-sm text-[12px] font-semibold"
              :style="{ borderColor: groupColor(groupOfNode(row.node)!.color) }"
            >{{ groupOfNode(row.node)!.name }}</span>

            <span
              v-else-if="inheritedGroup(row.node)"
              data-test="node-inherited"
              class="max-w-32 shrink-0 truncate text-[12px] text-muted"
            >{{ t("categories.via", { name: inheritedGroup(row.node)!.name }) }}</span>

            <DropdownMenuRoot>
              <DropdownMenuTrigger
                data-test="node-menu"
                class="flex size-8 shrink-0 items-center justify-center rounded-base hover:text-accent"
                :aria-label="t('categories.actions', { name: row.node.name })"
              >
                <span aria-hidden="true">⋯</span>
              </DropdownMenuTrigger>
              <DropdownMenuPortal>
                <DropdownMenuContent :class="menuClass" align="end" :side-offset="4">
                  <DropdownMenuLabel class="caps px-md py-xs text-muted">
                    {{ t("categories.addToGroup") }}
                  </DropdownMenuLabel>
                  <DropdownMenuItem
                    v-for="group in groupList"
                    :key="group.id"
                    :class="itemClass"
                    @select="addToGroup(row.node, group)"
                  >
                    <span
                      class="size-2.5 shrink-0 rounded-full"
                      :style="{ backgroundColor: groupColor(group.color) }"
                      aria-hidden="true"
                    />{{ group.name }}
                  </DropdownMenuItem>
                  <DropdownMenuItem v-if="groupList.length === 0" disabled :class="itemClass">
                    {{ t("categories.noGroupsToAdd") }}
                  </DropdownMenuItem>
                  <template v-if="groupOfNode(row.node)">
                    <DropdownMenuSeparator class="my-xs h-px bg-line" />
                    <DropdownMenuItem :class="itemClass" @select="removeFromGroup(row.node)">
                      {{ t("categories.removeFromGroup") }}
                    </DropdownMenuItem>
                  </template>
                </DropdownMenuContent>
              </DropdownMenuPortal>
            </DropdownMenuRoot>
          </li>
        </ul>
      </Panel>

    </template>

    <!-- Products to fix -->
    <Panel :title="t('categories.fix')">
      <Banner v-if="fixFailed" tone="warning" data-test="fix-error">{{ t("categories.fixLoadError") }}</Banner>
      <p v-else-if="!fixLoaded" data-test="fix-loading" class="text-muted" role="status">
        {{ t("categories.fixLoading") }}
      </p>
      <template v-else>
        <p class="mb-md text-[13px] text-muted">{{ t("categories.fixHelp") }}</p>
        <EmptyState v-if="fixRows.length === 0" bare :title="t('categories.fixEmpty')" />
        <div v-else>
          <div
            v-for="row in fixRows"
            :key="row.hqId"
            data-test="fix-row"
            class="flex items-center gap-sm"
          >
            <div class="min-w-0 flex-1">
              <ListRow
                :label="row.name"
                :sublabel="t('categories.spent', { amount: formatEuro(row.totalCents) })"
                :value="formatEuro(row.totalCents)"
              />
            </div>
            <AppButton :aria-label="t('categories.fixAction', { name: row.name })" @click="startFix(row)">
              {{ t("overview.fix") }}
            </AppButton>
          </div>
        </div>

        <h3 class="caps mb-xs mt-xl text-muted">{{ t("categories.overrides") }}</h3>
        <p v-if="overrideRows.length === 0" class="text-muted">{{ t("categories.overridesEmpty") }}</p>
        <div
          v-for="o in overrideRows"
          :key="o.hqId"
          data-test="override"
          class="flex items-center gap-sm"
        >
          <div class="min-w-0 flex-1">
            <ListRow :label="o.name" :sublabel="o.target" value="" :color="o.color" />
          </div>
          <AppButton
            :aria-label="t('categories.removeOverride', { name: o.name })"
            @click="removeOverride(o.hqId)"
          >
            {{ t("categories.delete") }}
          </AppButton>
        </div>
      </template>
    </Panel>

    <!-- Estimated categories -->
    <Panel v-if="fixLoaded && estimatedRows.length" :title="t('estimate.panel')" data-test="estimated-panel">
      <p class="mb-md text-[13px] text-muted">{{ t("estimate.panelHelp") }}</p>
      <div
        v-for="row in estimatedRows"
        :key="row.hqId"
        data-test="estimated-row"
        class="flex items-center gap-sm"
      >
        <div class="min-w-0 flex-1">
          <ListRow :label="row.name" :sublabel="row.path" :value="formatEuro(row.totalCents)" />
        </div>
        <EstimatedBadge />
        <AppButton :aria-label="t('categories.fixAction', { name: row.name })" @click="startFix(row)">
          {{ t("overview.fix") }}
        </AppButton>
      </div>
    </Panel>

    <!-- Edit group -->
    <AppDialog
      v-model:open="editOpen"
      :title="t('categories.rename')"
      :cancel-label="t('categories.cancel')"
      @submit="submitEdit"
    >
      <label class="flex flex-col gap-xs">
        <span class="text-[13px] text-muted">{{ t("categories.name") }}</span>
        <TextInput v-model="editName" name="edit-name" type="text" required />
      </label>
      <ColorChoice v-model="editColor" name="edit-color" />
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="save-group">
          {{ t("categories.save") }}
        </AppButton>
      </template>
    </AppDialog>

    <!-- Delete group -->
    <AppDialog
      v-model:open="deleteOpen"
      :title="t('categories.deleteTitle')"
      :description="t('categories.deleteBody', { name: deleting?.name ?? '' })"
      :cancel-label="t('categories.cancel')"
      @submit="confirmDelete"
    >
      <template #actions>
        <AppButton type="submit" variant="danger" data-test="confirm-delete">
          {{ t("categories.delete") }}
        </AppButton>
      </template>
    </AppDialog>

    <!-- Fix a product -->
    <AppDialog
      v-model:open="fixOpen"
      :title="t('categories.fixTitle', { name: fixing?.name ?? '' })"
      :description="t('categories.fixBody')"
      :cancel-label="t('categories.cancel')"
    >
      <section v-if="fixSuggestion" class="flex flex-col gap-xs" aria-labelledby="fix-suggestion-title">
        <h3 id="fix-suggestion-title" class="caps text-muted">{{ t("estimate.suggested") }}</h3>
        <button
          type="button"
          data-test="fix-suggestion"
          class="flex flex-col rounded-base bg-accent-soft px-md py-sm text-left text-accent-strong hover:underline"
          @click="fix({ taxonomy_id: fixSuggestion.path[fixSuggestion.path.length - 1].id })"
        >
          <span>{{ fixSuggestion.path.map((n) => n.name).join(" › ") }}</span>
          <span class="text-[13px]">{{ t("estimate.suggestedFrom", { title: fixSuggestion.title }) }}</span>
        </button>
      </section>

      <section class="flex flex-col gap-xs" aria-labelledby="fix-group-title">
        <h3 id="fix-group-title" class="caps text-muted">{{ t("categories.fixToGroup") }}</h3>
        <p v-if="groupList.length === 0" class="text-muted">{{ t("categories.noGroupsToAdd") }}</p>
        <button
          v-for="group in groupList"
          :key="group.id"
          type="button"
          data-test="fix-group"
          class="flex items-center gap-sm rounded-base border border-line px-md py-sm text-left hover:border-accent hover:bg-surface"
          @click="fix({ group_id: group.id })"
        >
          <span
            class="size-2.5 shrink-0 rounded-full"
            :style="{ backgroundColor: groupColor(group.color) }"
            aria-hidden="true"
          />{{ group.name }}
        </button>
      </section>

      <section class="flex flex-col gap-xs" aria-labelledby="fix-category-title">
        <h3 id="fix-category-title" class="caps text-muted">{{ t("categories.fixToCategory") }}</h3>
        <TextInput
          v-model="search"
          name="category-search"
          type="search"
          :aria-label="t('categories.search')"
          :placeholder="t('categories.search')"
        />
        <p v-if="search.trim() && matches.length === 0" class="text-muted">
          {{ t("categories.noMatches") }}
        </p>
        <button
          v-for="m in matches"
          :key="m.id"
          type="button"
          data-test="fix-category"
          class="rounded-base border border-line px-md py-sm text-left hover:border-accent hover:bg-surface"
          @click="fix({ taxonomy_id: m.id })"
        >
          {{ m.path }}
        </button>
      </section>
    </AppDialog>
  </div>
</template>
