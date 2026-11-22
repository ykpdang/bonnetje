<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ApiError } from "../api/client";
import {
  createHousehold,
  createInvite,
  deleteHousehold,
  getHousehold,
  removeMember,
  renameHousehold,
  setMemberRole,
} from "../api/endpoints";
import type { Household, Invite } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppDialog from "../components/AppDialog.vue";
import Banner from "../components/Banner.vue";
import Panel from "../components/Panel.vue";
import TextInput from "../components/TextInput.vue";
import { useAsync } from "../composables/useAsync";
import { useChange } from "../composables/useChange";
import { useMe } from "../composables/useMe";
import { formatDay } from "../lib/format";

const { t } = useI18n();
const { fetch: fetchMe, reload: reloadMe } = useMe();
const { failed, change: runChange } = useChange();

interface Loaded {
  userId: string;
  households: Household[];
}

/** The user's households with their members, in the order the API lists them. */
async function load(): Promise<Loaded> {
  const me = await fetchMe();
  const households = await Promise.all(me.households.map((h) => getHousehold(h.id)));
  return { userId: me.id, households };
}

const loaded = useAsync(load);
const userId = computed(() => loaded.data.value?.userId ?? "");
const households = computed(() => loaded.data.value?.households ?? []);

/** The household whose last owner tried to leave, which shows its own explanation. */
const lastOwner = ref<string | null>(null);

/**
 * Run a change, then reload the households, which also refreshes the scope
 * switcher. A `last_owner` conflict shows its own explanation on the household;
 * any other failure shows a banner.
 *
 * :return: whether the change succeeded.
 */
function change(householdId: string, action: () => Promise<unknown>): Promise<boolean> {
  lastOwner.value = null;
  return runChange(action, [loaded.reload, reloadMe], (e) => {
    if (e instanceof ApiError && e.status === 409 && e.detail === "last_owner") {
      lastOwner.value = householdId;
      return true;
    }
    return false;
  });
}

const roleOf = (h: Household, id: string) => h.members.find((m) => m.user_id === id)?.role;
const isOwner = (h: Household) => roleOf(h, userId.value) === "owner";

// ---- create ----

const newName = ref("");

async function submitCreate() {
  const name = newName.value.trim();
  if (!name) return;
  if (await change("", () => createHousehold(name))) newName.value = "";
}

// ---- rename ----

const renaming = ref<Household | null>(null);
const renameValue = ref("");
const renameOpen = computed({
  get: () => renaming.value !== null,
  set: (open) => {
    if (!open) renaming.value = null;
  },
});

function startRename(h: Household) {
  renaming.value = h;
  renameValue.value = h.name;
}

async function submitRename() {
  const h = renaming.value;
  const name = renameValue.value.trim();
  if (!h || !name) return;
  renaming.value = null;
  await change(h.id, () => renameHousehold(h.id, name));
}

// ---- invites ----

const invites = ref<Record<string, Invite>>({});
const copied = ref<string | null>(null);
const urlInputs = new Map<string, InstanceType<typeof TextInput>>();

async function invite(h: Household) {
  copied.value = null;
  await change(h.id, async () => {
    invites.value = { ...invites.value, [h.id]: await createInvite(h.id) };
  });
}

/** Copy the invite link. Without clipboard access the text is selected for manual copying. */
async function copy(h: Household) {
  const input = urlInputs.get(h.id);
  const url = invites.value[h.id]?.url;
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    copied.value = h.id;
  } catch {
    input?.focus();
    input?.select();
    copied.value = null;
  }
}

// ---- confirmations ----

interface Confirmation {
  kind: "delete" | "leave" | "remove";
  title: string;
  body: string;
  action: string;
  run: () => Promise<unknown>;
  householdId: string;
}

const pending = ref<Confirmation | null>(null);
const confirmOpen = computed({
  get: () => pending.value !== null,
  set: (open) => {
    if (!open) pending.value = null;
  },
});

const askDelete = (h: Household) =>
  (pending.value = {
    kind: "delete",
    title: t("households.deleteTitle"),
    body: t("households.deleteBody", { name: h.name }),
    action: t("households.delete"),
    run: () => deleteHousehold(h.id),
    householdId: h.id,
  });

const askLeave = (h: Household) =>
  (pending.value = {
    kind: "leave",
    title: t("households.leaveTitle"),
    body: t("households.leaveBody", { name: h.name }),
    action: t("households.leave"),
    run: () => removeMember(h.id, userId.value),
    householdId: h.id,
  });

const askRemove = (h: Household, member: Household["members"][number]) =>
  (pending.value = {
    kind: "remove",
    title: t("households.removeTitle"),
    body: t("households.removeBody", { name: member.display_name, household: h.name }),
    action: t("households.remove"),
    run: () => removeMember(h.id, member.user_id),
    householdId: h.id,
  });

async function confirm() {
  const p = pending.value;
  if (!p) return;
  pending.value = null;
  await change(p.householdId, p.run);
}

const makeOwner = (h: Household, userIdToPromote: string) =>
  change(h.id, () => setMemberRole(h.id, userIdToPromote, "owner"));
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="sr-only">{{ t("routes.households") }}</h1>
    <Banner v-if="loaded.error.value" tone="warning">{{ t("households.loadError") }}</Banner>
    <Banner v-if="failed" tone="warning">{{ t("households.saveError") }}</Banner>

    <Panel :title="t('households.createTitle')">
      <p class="mb-md text-[13px] text-muted">{{ t("households.intro") }}</p>
      <form data-test="create-household" class="flex flex-wrap items-end gap-sm" @submit.prevent="submitCreate">
        <label class="flex min-w-0 flex-1 flex-col gap-xs">
          <span class="text-[13px] text-muted">{{ t("households.name") }}</span>
          <TextInput v-model="newName" name="household-name" type="text" required />
        </label>
        <AppButton type="submit" variant="primary">{{ t("households.create") }}</AppButton>
      </form>
    </Panel>

    <template v-if="loaded.data.value">
      <p v-if="households.length === 0" class="card px-lg py-xl text-center text-muted">{{ t("households.empty") }}</p>

      <Panel v-for="h in households" :key="h.id" :title="h.name" data-test="household">
        <h3 class="caps mb-xs text-muted">{{ t("households.members") }}</h3>
        <ul class="flex flex-col">
          <li
            v-for="m in h.members"
            :key="m.user_id"
            data-test="member"
            class="flex flex-wrap items-center gap-sm border-b border-line py-sm last:border-b-0"
          >
            <span class="min-w-0 flex-1 truncate font-medium" :title="m.display_name">
              {{ m.display_name }}
              <span v-if="m.user_id === userId" class="font-normal text-muted">({{ t("households.you") }})</span>
            </span>
            <span class="rounded-full px-sm text-[12px] font-semibold" :class="m.role === 'owner' ? 'bg-accent-soft text-accent-strong' : 'bg-surface text-muted'">
              {{ t(m.role === "owner" ? "households.owner" : "households.member") }}
            </span>
            <template v-if="isOwner(h)">
              <AppButton
                v-if="m.role === 'member'"
                data-test="make-owner"
                :aria-label="t('households.makeOwnerAction', { name: m.display_name, household: h.name })"
                @click="makeOwner(h, m.user_id)"
              >
                {{ t("households.makeOwner") }}
              </AppButton>
              <AppButton
                v-if="m.user_id !== userId"
                data-test="remove-member"
                :aria-label="t('households.removeAction', { name: m.display_name, household: h.name })"
                @click="askRemove(h, m)"
              >
                {{ t("households.remove") }}
              </AppButton>
            </template>
          </li>
        </ul>

        <Banner v-if="lastOwner === h.id" tone="warning" data-test="last-owner" class="mt-md">
          {{ t("households.lastOwner") }}
        </Banner>

        <div v-if="invites[h.id]" class="mt-md flex flex-col gap-xs" data-test="invite-box">
          <label class="flex flex-col gap-xs">
            <span class="text-[13px] text-muted">{{ t("households.inviteLink") }}</span>
            <span class="flex flex-wrap gap-sm">
              <TextInput
                :ref="(el) => (el ? urlInputs.set(h.id, el as InstanceType<typeof TextInput>) : urlInputs.delete(h.id))"
                data-test="invite-url"
                type="text"
                readonly
                :model-value="invites[h.id].url"
                class="min-w-0 flex-1 basis-[12rem]"
                @focus="($event.target as HTMLInputElement).select()"
              />
              <AppButton data-test="copy-invite" @click="copy(h)">
                {{ t("households.copy") }}
              </AppButton>
            </span>
          </label>
          <p data-test="invite-expiry" class="text-[13px] text-muted">
            {{ t("households.inviteExpires", { date: formatDay(invites[h.id].expires_at) }) }}
          </p>
          <p v-if="copied === h.id" role="status" class="text-[13px] font-semibold text-down">{{ t("households.copied") }}</p>
        </div>

        <div class="mt-lg flex flex-wrap gap-sm border-t border-line pt-lg">
          <AppButton v-if="isOwner(h)" variant="primary" data-test="invite" @click="invite(h)">
            {{ t("households.invite") }}
          </AppButton>
          <AppButton
            v-if="isOwner(h)"
            data-test="rename-household"
            :aria-label="t('households.renameAction', { name: h.name })"
            @click="startRename(h)"
          >
            {{ t("households.rename") }}
          </AppButton>
          <AppButton
            v-if="isOwner(h)"
            data-test="delete-household"
            :aria-label="t('households.deleteAction', { name: h.name })"
            @click="askDelete(h)"
          >
            {{ t("households.delete") }}
          </AppButton>
          <AppButton
            data-test="leave"
            :aria-label="t('households.leaveAction', { name: h.name })"
            @click="askLeave(h)"
          >
            {{ t("households.leave") }}
          </AppButton>
        </div>
      </Panel>
    </template>

    <!-- Rename -->
    <AppDialog
      v-model:open="renameOpen"
      :title="t('households.renameTitle')"
      :cancel-label="t('households.cancel')"
      @submit="submitRename"
    >
      <label class="flex flex-col gap-xs">
        <span class="text-[13px] text-muted">{{ t("households.name") }}</span>
        <TextInput v-model="renameValue" name="rename-household" type="text" required />
      </label>
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="save-rename">
          {{ t("households.save") }}
        </AppButton>
      </template>
    </AppDialog>

    <!-- Confirm delete, leave or remove -->
    <AppDialog
      v-model:open="confirmOpen"
      :title="pending?.title ?? ''"
      :description="pending?.body ?? ''"
      :cancel-label="t('households.cancel')"
      @submit="confirm"
    >
      <template #actions>
        <AppButton type="submit" variant="danger" :data-test="`confirm-${pending?.kind ?? ''}`">
          {{ pending?.action }}
        </AppButton>
      </template>
    </AppDialog>
  </div>
</template>
