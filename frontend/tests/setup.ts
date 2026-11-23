import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";
import { disableAutoUnmount, enableAutoUnmount } from "@vue/test-utils";
import { delay, http } from "msw";
import { fixtures } from "../src/mocks/fixtures";
import { handlers, makeDb } from "../src/mocks/handlers";
import { server } from "../src/mocks/node";
import { i18n } from "../src/i18n";
import { forgetStoredAnswers } from "../src/api/storedAnswers";
import { clearMe } from "../src/composables/useMe";
import { clearScopeNotice } from "../src/composables/useScope";
import { helpOpen, searchOpen } from "../src/composables/useShortcuts";
import { stopToday } from "../src/composables/useToday";
import { forgetRequests, trackRequests } from "./network";

/**
 * The environment and the module registry are shared by the files of one
 * worker (isolate: false), so everything a test can change is put back here,
 * after every test. A file may opt out of the DOM with a
 * "@vitest-environment node" comment.
 */
const locale = i18n.global.locale as unknown as { value: string };
const defaultLocale = locale.value;
const hasDom = typeof window !== "undefined";

/** Set TEST_RESPONSE_DELAY_MS to slow every response, as on a busy CI runner. */
const RESPONSE_DELAY_MS = Number(process.env.TEST_RESPONSE_DELAY_MS ?? 0);

let stopTracking = () => {};

beforeAll(() => {
  if (hasDom) window.history.replaceState(null, "", "/");
  server.listen({ onUnhandledFrame: "error" });
  stopTracking = trackRequests();
});
beforeEach(() => {
  // A fresh database per test, so mutations never leak between tests.
  server.use(...handlers(makeDb(fixtures)));
  if (RESPONSE_DELAY_MS > 0) {
    // Answers nothing after the delay, so the request goes on to the real handlers.
    server.use(http.all("*", () => delay(RESPONSE_DELAY_MS).then(() => undefined)));
  }
});
afterEach(async () => {
  server.resetHandlers();
  forgetRequests();
  if (hasDom) stopToday();
  clearMe();
  await forgetStoredAnswers();
  clearScopeNotice();
  searchOpen.value = false;
  helpOpen.value = false;
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  locale.value = defaultLocale;
  if (!hasDom) return;
  document.body.innerHTML = "";
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});
// Unmount every mounted wrapper after each test, so no component keeps its
// window listeners (keyboard shortcuts) alive for the next test. Hooks run in
// reverse order, so this runs before the cleanup above. This file runs once per
// spec file in a shared worker, so the previous file's setup is undone first.
disableAutoUnmount();
enableAutoUnmount(afterEach);
afterAll(() => {
  stopTracking();
  server.close();
});
