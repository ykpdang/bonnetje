<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
  createAccountInvite,
  createAdminUser,
  createPasswordLink,
  deleteAdminUser,
  getAdminHealth,
  getAdminUsers,
  getInstanceSettings,
  linkOidcUser,
  updateAdminUser,
  updateInstanceSettings,
} from "../api/endpoints";
import type { AccountLink, AdminUser } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppDialog from "../components/AppDialog.vue";
import Banner from "../components/Banner.vue";
import CopyLink from "../components/CopyLink.vue";
import FormField from "../components/FormField.vue";
import Panel from "../components/Panel.vue";
import TextInput from "../components/TextInput.vue";
import AdminHealthPanel from "../components/admin/AdminHealthPanel.vue";
import AppSettingsPanel from "../components/admin/AppSettingsPanel.vue";
import NewAccountFields from "../components/NewAccountFields.vue";
import { useAsync } from "../composables/useAsync";
import { useMe } from "../composables/useMe";
import { cleanAccount, emptyAccount } from "../lib/accounts";
import { errorText } from "../lib/apiErrors";
import { formatDateTime } from "../lib/format";

const FORBIDDEN = 403;

const { t } = useI18n();
const { me } = useMe();

const users = useAsync(() => getAdminUsers());
const instance = useAsync(() => getInstanceSettings());
const health = useAsync(() => getAdminHealth());

const forbidden = computed(() => users.error.value?.status === FORBIDDEN);
const list = computed(() => users.data.value ?? []);
/** Unused-looking accounts that log in through OIDC only, which a local account can take over. */
const oidcOnly = computed(() => list.value.filter((u) => u.auth_methods.length === 1 && u.auth_methods[0] === "oidc"));

/** The message of the last failed action, or null. */
const actionError = ref<string | null>(null);
const busy = ref(false);

/**
 * Run an action. A failure shows its message above the list.
 *
 * :return: whether it succeeded.
 */
async function act(action: () => Promise<void>): Promise<boolean> {
  actionError.value = null;
  busy.value = true;
  try {
    await action();
    return true;
  } catch (e) {
    actionError.value = errorText(e);
    return false;
  } finally {
    busy.value = false;
  }
}

function replaceUser(user: AdminUser) {
  users.data.value = list.value.map((u) => (u.id === user.id ? user : u));
}

const isSelf = (u: AdminUser) => u.id === me.value?.id;

// ---- a link to hand on: a new user's password link, a reset link or an invite ----

const shown = ref<{ title: string; body: string; link: AccountLink } | null>(null);
const shownOpen = computed({
  get: () => shown.value !== null,
  set: (open: boolean) => {
    if (!open) shown.value = null;
  },
});

// ---- per-user actions ----

const toggleDisabled = (u: AdminUser) => act(async () => replaceUser(await updateAdminUser(u.id, { disabled: !u.disabled })));
const toggleAdmin = (u: AdminUser) => act(async () => replaceUser(await updateAdminUser(u.id, { is_admin: !u.is_admin })));

const passwordLink = (u: AdminUser) =>
  act(async () => {
    const link = await createPasswordLink(u.id);
    shown.value = { title: t("admin.links.resetTitle", { name: u.name }), body: t("admin.links.resetBody"), link };
  });

// ---- create a user ----

const createOpen = ref(false);
const newUser = ref(emptyAccount());
const newUserAdmin = ref(false);
const createError = ref<string | null>(null);

function openCreate() {
  newUser.value = emptyAccount();
  newUserAdmin.value = false;
  createError.value = null;
  createOpen.value = true;
}

async function submitCreate() {
  createError.value = null;
  busy.value = true;
  try {
    const { password: _password, ...fields } = cleanAccount(newUser.value);
    const created = await createAdminUser({ ...fields, is_admin: newUserAdmin.value });
    users.data.value = [...list.value, created.user];
    createOpen.value = false;
    shown.value = {
      title: t("admin.links.createdTitle", { name: created.user.name }),
      body: t("admin.links.createdBody"),
      link: created.password_link,
    };
  } catch (e) {
    createError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// ---- invite ----

const inviteOpen = ref(false);
const inviteDays = ref("7");
const inviteError = ref<string | null>(null);
const inviteDaysValid = computed(() => /^\d+$/.test(inviteDays.value) && Number(inviteDays.value) >= 1 && Number(inviteDays.value) <= 30);

function openInvite() {
  inviteDays.value = "7";
  inviteError.value = null;
  inviteOpen.value = true;
}

async function submitInvite() {
  if (!inviteDaysValid.value) return;
  inviteError.value = null;
  busy.value = true;
  try {
    const link = await createAccountInvite(Number(inviteDays.value));
    inviteOpen.value = false;
    shown.value = { title: t("admin.links.inviteTitle"), body: t("admin.links.inviteBody"), link };
  } catch (e) {
    inviteError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// ---- delete ----

const deleting = ref<AdminUser | null>(null);
const deleteTyped = ref("");
const deleteError = ref<string | null>(null);
const deleteOpen = computed({
  get: () => deleting.value !== null,
  set: (open: boolean) => {
    if (!open) deleting.value = null;
  },
});

function openDelete(u: AdminUser) {
  deleting.value = u;
  deleteTyped.value = "";
  deleteError.value = null;
}

const usersPanel = ref<InstanceType<typeof Panel> | null>(null);
/** Where focus goes when the delete dialog closes after a deletion; the deleted row is gone. */
let focusAfterDelete: HTMLElement | null = null;

/**
 * The row after a user's row, or else the users heading.
 *
 * :return: the element to focus, or null when neither is on the page.
 */
function focusTargetAfter(user: AdminUser): HTMLElement | null {
  const index = list.value.findIndex((u) => u.id === user.id);
  const next = list.value[index + 1];
  const root = usersPanel.value?.$el as HTMLElement | undefined;
  return (
    (next && root?.querySelector<HTMLElement>(`[data-user-id="${next.id}"]`)) ||
    root?.querySelector<HTMLElement>("h2") ||
    null
  );
}

function deleteDialogClosed(event: Event) {
  if (!focusAfterDelete) return;
  event.preventDefault();
  if (!focusAfterDelete.hasAttribute("tabindex")) focusAfterDelete.setAttribute("tabindex", "-1");
  focusAfterDelete.focus();
  focusAfterDelete = null;
}

async function submitDelete() {
  const user = deleting.value;
  if (!user || deleteTyped.value !== user.name) return;
  deleteError.value = null;
  busy.value = true;
  try {
    await deleteAdminUser(user.id, deleteTyped.value);
    focusAfterDelete = focusTargetAfter(user);
    users.data.value = list.value.filter((u) => u.id !== user.id);
    deleting.value = null;
  } catch (e) {
    deleteError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// ---- link a local account with an OIDC-only one ----

const linking = ref<AdminUser | null>(null);
const linkTarget = ref("");
/** The local username and the OIDC account's email, typed by the admin as confirmation. */
const linkUsername = ref("");
const linkEmail = ref("");
const linkError = ref<string | null>(null);
const linkOpen = computed({
  get: () => linking.value !== null,
  set: (open: boolean) => {
    if (!open) linking.value = null;
  },
});
const linkChoices = computed(() => oidcOnly.value.filter((u) => u.id !== linking.value?.id));
const linkReady = computed(() => Boolean(linkTarget.value && linkUsername.value.trim() && linkEmail.value.trim()));

function openLink(u: AdminUser) {
  linking.value = u;
  linkTarget.value = linkChoices.value.find((c) => c.email && c.email.toLowerCase() === u.email?.toLowerCase())?.id ?? "";
  linkUsername.value = "";
  linkEmail.value = "";
  linkError.value = null;
}

async function submitLink() {
  const user = linking.value;
  if (!user || !linkReady.value) return;
  linkError.value = null;
  busy.value = true;
  try {
    const merged = await linkOidcUser(user.id, linkTarget.value, {
      username: linkUsername.value.trim(),
      email: linkEmail.value.trim(),
    });
    const gone = linkTarget.value;
    users.data.value = list.value.filter((u) => u.id !== gone).map((u) => (u.id === merged.id ? merged : u));
    linking.value = null;
  } catch (e) {
    linkError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// ---- registration ----

const registrationSaved = ref(false);

/** Save the registration checkbox; when saving fails, the box goes back to the stored setting. */
async function setRegistration(box: HTMLInputElement) {
  registrationSaved.value = false;
  const saved = await act(async () => {
    instance.data.value = await updateInstanceSettings({ registration_open: box.checked });
  });
  if (saved) {
    registrationSaved.value = true;
  } else {
    box.checked = instance.data.value?.registration_open ?? false;
  }
}

// ---- display ----

function methodsLabel(u: AdminUser): string {
  if (u.auth_methods.length === 0) return t("admin.methods.none");
  return u.auth_methods.map((m) => t(`admin.methods.${m}`)).join(", ");
}

function ahLabel(u: AdminUser): string {
  return t(`admin.ah.${u.ah_status ?? "none"}`);
}

/** The latest sync problem: a failed job, else the account's last sync error. */
function syncProblem(u: AdminUser): string | null {
  if (u.last_job_state === "failed") return u.last_job_error ?? t("admin.health.noMessage");
  return u.ah_last_sync_error;
}

const when = (iso: string | null) => (iso ? formatDateTime(iso) : t("settings.never"));
</script>

<template>
  <div class="flex flex-col gap-lg">
    <h1 class="text-[22px] font-bold">{{ t("routes.admin") }}</h1>

    <Banner v-if="forbidden" tone="warning" data-test="admin-forbidden">{{ t("admin.forbidden") }}</Banner>
    <template v-else>
      <p class="text-muted">{{ t("admin.intro") }}</p>
      <Banner v-if="actionError" tone="warning" data-test="admin-error">{{ actionError }}</Banner>

      <Panel ref="usersPanel" :title="t('admin.users.title')">
        <template #actions>
          <AppButton data-test="open-invite" @click="openInvite">{{ t("admin.invite.open") }}</AppButton>
          <AppButton variant="primary" data-test="open-create" @click="openCreate">{{ t("admin.create.open") }}</AppButton>
        </template>
        <Banner v-if="users.error.value" tone="warning">{{ t("admin.loadError") }}</Banner>
        <ul v-else-if="users.data.value" data-test="user-list">
          <li
            v-for="u in list"
            :key="u.id"
            data-test="user"
            :data-user-id="u.id"
            tabindex="-1"
            class="flex flex-col gap-sm border-b border-line py-md first:pt-0 last:border-b-0 last:pb-0"
          >
            <div class="flex flex-wrap items-baseline gap-x-sm gap-y-xs">
              <h3 class="font-semibold" data-test="user-name">{{ u.name }}</h3>
              <span v-if="isSelf(u)" class="rounded-full bg-surface px-sm text-[12px] font-semibold text-muted">{{ t("admin.badges.you") }}</span>
              <span v-if="u.is_admin" class="rounded-full bg-accent-soft px-sm text-[12px] font-semibold text-accent-strong" data-test="badge-admin">{{ t("admin.badges.admin") }}</span>
              <span v-if="u.disabled" class="rounded-full bg-warn-soft px-sm text-[12px] font-semibold text-warn" data-test="badge-disabled">{{ t("admin.badges.disabled") }}</span>
              <span class="w-full text-[13px] text-muted sm:w-auto">
                {{ [u.username, u.email].filter(Boolean).join(" · ") }}
              </span>
            </div>
            <dl class="grid grid-cols-[auto_1fr] gap-x-lg gap-y-xs text-[14px] md:grid-cols-[auto_1fr_auto_1fr]">
              <dt class="text-muted">{{ t("admin.users.created") }}</dt>
              <dd>{{ formatDateTime(u.created_at) }}</dd>
              <dt class="text-muted">{{ t("admin.users.lastLogin") }}</dt>
              <dd>{{ when(u.last_login_at) }}</dd>
              <dt class="text-muted">{{ t("admin.users.methods") }}</dt>
              <dd data-test="user-methods">{{ methodsLabel(u) }}</dd>
              <dt class="text-muted">{{ t("admin.users.ah") }}</dt>
              <dd data-test="user-ah">{{ ahLabel(u) }}</dd>
              <dt class="text-muted">{{ t("admin.users.lastSync") }}</dt>
              <dd>{{ when(u.ah_last_sync_at) }}</dd>
            </dl>
            <p v-if="syncProblem(u)" class="rounded-base bg-warn-soft px-md py-xs text-[14px]" data-test="user-sync-error">
              {{ t("admin.users.syncProblem", { error: syncProblem(u) }) }}
            </p>
            <div class="flex flex-wrap gap-sm">
              <template v-if="!isSelf(u)">
                <AppButton data-test="toggle-disabled" :disabled="busy" @click="toggleDisabled(u)">
                  {{ u.disabled ? t("admin.actions.enable") : t("admin.actions.disable") }}
                </AppButton>
                <AppButton data-test="toggle-admin" :disabled="busy" @click="toggleAdmin(u)">
                  {{ u.is_admin ? t("admin.actions.removeAdmin") : t("admin.actions.makeAdmin") }}
                </AppButton>
              </template>
              <AppButton v-if="u.username" data-test="password-link" :disabled="busy" @click="passwordLink(u)">
                {{ t("admin.actions.passwordLink") }}
              </AppButton>
              <AppButton
                v-if="u.username && !u.auth_methods.includes('oidc') && oidcOnly.some((o) => o.id !== u.id)"
                data-test="link-oidc"
                :disabled="busy"
                @click="openLink(u)"
              >
                {{ t("admin.actions.linkOidc") }}
              </AppButton>
              <AppButton v-if="!isSelf(u)" variant="danger" data-test="delete-user" :disabled="busy" @click="openDelete(u)">
                {{ t("admin.actions.delete") }}
              </AppButton>
            </div>
          </li>
        </ul>
      </Panel>

      <Panel :title="t('admin.registration.title')">
        <Banner v-if="instance.error.value" tone="warning">{{ t("admin.loadError") }}</Banner>
        <template v-else-if="instance.data.value">
          <label class="flex items-start gap-sm">
            <input
              type="checkbox"
              class="mt-[5px] size-4 accent-[var(--color-accent)]"
              data-test="registration-open"
              :checked="instance.data.value.registration_open"
              :disabled="busy"
              @change="setRegistration($event.target as HTMLInputElement)"
            />
            <span>
              {{ t("admin.registration.label") }}
              <span class="block text-[13px] text-muted">{{ t("admin.registration.help") }}</span>
            </span>
          </label>
          <p v-if="registrationSaved" role="status" class="mt-sm text-[13px] text-muted" data-test="registration-saved">
            {{ instance.data.value.registration_open ? t("admin.registration.nowOpen") : t("admin.registration.nowClosed") }}
          </p>
        </template>
      </Panel>

      <AppSettingsPanel />

      <Banner v-if="health.error.value" tone="warning">{{ t("admin.loadError") }}</Banner>
      <AdminHealthPanel v-else-if="health.data.value" :health="health.data.value" :users="list" />
    </template>

    <AppDialog v-model:open="createOpen" :title="t('admin.create.title')" :description="t('admin.create.body')" :cancel-label="t('settings.cancel')" @submit="submitCreate">
      <Banner v-if="createError" tone="warning" data-test="create-error">{{ createError }}</Banner>
      <NewAccountFields v-model="newUser" :with-password="false" />
      <label class="flex items-center gap-sm">
        <input v-model="newUserAdmin" type="checkbox" class="size-4 accent-[var(--color-accent)]" data-test="create-admin" />
        {{ t("admin.create.admin") }}
      </label>
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="create-submit" :disabled="busy || !newUser.username.trim()">
          {{ t("admin.create.submit") }}
        </AppButton>
      </template>
    </AppDialog>

    <AppDialog v-model:open="inviteOpen" :title="t('admin.invite.title')" :description="t('admin.invite.body')" :cancel-label="t('settings.cancel')" @submit="submitInvite">
      <Banner v-if="inviteError" tone="warning" data-test="invite-error">{{ inviteError }}</Banner>
      <FormField v-slot="{ hintId }" :label="t('admin.invite.days')" :hint="t('admin.invite.daysHint')">
        <TextInput
          v-model="inviteDays"
          type="number"
          min="1"
          max="30"
          step="1"
          inputmode="numeric"
          class="w-[7rem]"
          data-test="invite-days"
          :aria-describedby="hintId"
          :aria-invalid="!inviteDaysValid"
        />
      </FormField>
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="invite-submit" :disabled="busy || !inviteDaysValid">
          {{ t("admin.invite.submit") }}
        </AppButton>
      </template>
    </AppDialog>

    <AppDialog v-model:open="shownOpen" :title="shown?.title" :description="shown?.body" :cancel-label="t('admin.links.done')">
      <template v-if="shown">
        <CopyLink :url="shown.link.url" :label="t('admin.links.label')" />
        <p class="text-[13px] text-muted" data-test="link-expires">
          {{ t("admin.links.expires", { date: formatDateTime(shown.link.expires_at) }) }}
        </p>
      </template>
    </AppDialog>

    <AppDialog
      v-model:open="deleteOpen"
      :title="t('admin.delete.title', { name: deleting?.name ?? '' })"
      :description="t('admin.delete.body')"
      :cancel-label="t('settings.cancel')"
      @submit="submitDelete"
      @close-auto-focus="deleteDialogClosed"
    >
      <Banner v-if="deleteError" tone="warning" data-test="delete-user-error">{{ deleteError }}</Banner>
      <FormField v-if="deleting" :label="t('admin.delete.type', { name: deleting.name })">
        <TextInput v-model="deleteTyped" autocomplete="off" spellcheck="false" data-test="delete-user-confirm" />
      </FormField>
      <template #actions>
        <AppButton type="submit" variant="danger" data-test="delete-user-submit" :disabled="busy || deleteTyped !== deleting?.name">
          {{ t("admin.delete.submit") }}
        </AppButton>
      </template>
    </AppDialog>

    <AppDialog
      v-model:open="linkOpen"
      :title="t('admin.link.title', { name: linking?.name ?? '' })"
      :description="t('admin.link.body')"
      :cancel-label="t('settings.cancel')"
      @submit="submitLink"
    >
      <Banner v-if="linkError" tone="warning" data-test="link-error">{{ linkError }}</Banner>
      <label class="flex flex-col gap-xs text-[13px] font-medium">
        {{ t("admin.link.choose") }}
        <select v-model="linkTarget" class="field text-[15px] font-normal" data-test="link-target">
          <option value="" disabled>{{ t("admin.link.pick") }}</option>
          <option v-for="c in linkChoices" :key="c.id" :value="c.id">
            {{ c.email ? `${c.name} (${c.email})` : c.name }}
          </option>
        </select>
      </label>
      <p class="text-[13px] text-muted" data-test="link-warning">{{ t("admin.link.samePerson") }}</p>
      <FormField v-if="linking" :label="t('admin.link.typeUsername', { name: linking.name })">
        <TextInput v-model="linkUsername" autocomplete="off" spellcheck="false" data-test="link-confirm-username" />
      </FormField>
      <FormField :label="t('admin.link.typeEmail')">
        <TextInput v-model="linkEmail" type="email" autocomplete="off" spellcheck="false" data-test="link-confirm-email" />
      </FormField>
      <template #actions>
        <AppButton type="submit" variant="primary" data-test="link-submit" :disabled="busy || !linkReady">
          {{ t("admin.link.submit") }}
        </AppButton>
      </template>
    </AppDialog>
  </div>
</template>
