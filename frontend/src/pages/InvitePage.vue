<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ApiError } from "../api/client";
import { acceptInvite, previewInvite } from "../api/endpoints";
import type { InvitePreview } from "../api/types";
import AppButton from "../components/AppButton.vue";
import Banner from "../components/Banner.vue";
import { useMe } from "../composables/useMe";
import { householdScope } from "../composables/useScope";

const NOT_FOUND = 404;
const GONE = 410;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { reload: reloadMe } = useMe();

/** The token from the link; it stays in this page's memory after the address bar drops it. */
const token = typeof route.params.token === "string" ? route.params.token : "";

const state = ref<"loading" | "ready" | "joining" | "invalid" | "loadFailed" | "joinFailed">("loading");
const preview = ref<InvitePreview | null>(null);

const isInvalid = (e: unknown) => e instanceof ApiError && (e.status === GONE || e.status === NOT_FOUND);

/** Show which household the link joins. Joining waits for the user to press the button. */
async function load() {
  if (!token) {
    state.value = "invalid";
    return;
  }
  state.value = "loading";
  try {
    preview.value = await previewInvite(token);
    state.value = "ready";
    // Logged in by now, so a login redirect no longer needs the token in the address.
    window.history.replaceState(window.history.state, "", `${import.meta.env.BASE_URL}invite`);
  } catch (e) {
    state.value = isInvalid(e) ? "invalid" : "loadFailed";
  }
}

/** Join the household, then show its spending. */
async function join() {
  state.value = "joining";
  try {
    const household = await acceptInvite(token);
    await reloadMe();
    await router.replace({ path: "/", query: { scope: householdScope(household.id) } });
  } catch (e) {
    state.value = isInvalid(e) ? "invalid" : "joinFailed";
  }
}

onMounted(load);
</script>

<template>
  <div class="flex max-w-prose flex-col items-start gap-md">
    <h1 class="text-[22px] font-bold">{{ t("invite.title") }}</h1>
    <p v-if="state === 'loading'" role="status" class="text-muted">{{ t("invite.loading") }}</p>
    <Banner v-else-if="state === 'invalid'" tone="warning">{{ t("invite.invalid") }}</Banner>
    <template v-else-if="state === 'loadFailed'">
      <Banner tone="warning">{{ t("invite.loadFailed") }}</Banner>
      <AppButton @click="load">{{ t("invite.retry") }}</AppButton>
    </template>
    <template v-else-if="preview">
      <p data-test="invite-question">
        {{
          preview.inviter_name
            ? t("invite.question", { inviter: preview.inviter_name, household: preview.household_name })
            : t("invite.questionNoInviter", { household: preview.household_name })
        }}
      </p>
      <p class="text-muted">{{ t("invite.shares") }}</p>
      <Banner v-if="state === 'joinFailed'" tone="warning">{{ t("invite.failed") }}</Banner>
      <p v-if="state === 'joining'" role="status" class="text-muted">{{ t("invite.joining") }}</p>
      <div class="flex flex-wrap gap-sm">
        <AppButton variant="primary" data-test="join" :disabled="state === 'joining'" @click="join">
          {{ t("invite.join") }}
        </AppButton>
        <AppButton to="/households">{{ t("invite.notNow") }}</AppButton>
      </div>
    </template>
    <AppButton v-if="state === 'invalid' || state === 'loadFailed'" to="/households">
      {{ t("invite.toHouseholds") }}
    </AppButton>
  </div>
</template>
