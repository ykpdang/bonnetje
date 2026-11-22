import { onBeforeUnmount, onMounted, ref } from "vue";
import { getAhAccount } from "../api/endpoints";
import type { AhAccount } from "../api/types";

/** How often the account is polled while a sync runs. */
export const POLL_MS = 10_000;
/** How often it is polled while a page that shows sync progress is open. */
export const FAST_POLL_MS = 2_000;

const account = ref<AhAccount | null>(null);
const loadFailed = ref(false);
/** Goes up when new receipts may have arrived, so pages refetch their data. */
export const dataVersion = ref(0);
/** Goes up when a sync has just finished, for data that is not worth refetching on each bump. */
export const syncFinished = ref(0);

let watchers = 0;
let fastWatchers = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let requests = 0;

const syncing = () => account.value !== null && account.value.sync.state !== "idle";

function stopTimer() {
  clearTimeout(timer);
  timer = undefined;
}

/**
 * Poll again while a sync is queued or running and the tab is visible. While no
 * state is known yet (the first check failed), retry at the slow interval.
 */
function schedule() {
  stopTimer();
  const wanted = syncing() || account.value === null;
  if (watchers === 0 || !wanted || document.visibilityState === "hidden") return;
  timer = setTimeout(refresh, fastWatchers > 0 ? FAST_POLL_MS : POLL_MS);
}

/**
 * Take over a newer account state, such as the answer to starting a sync.
 *
 * A fetch that is still in flight is older than this state and gets ignored.
 */
export function adopt(next: AhAccount) {
  requests += 1;
  apply(next);
}

/**
 * Bumps the data version when the sync finished more receipts since the previous
 * state, and once more when the sync goes back to idle.
 */
function apply(next: AhAccount) {
  const before = account.value?.sync;
  account.value = next;
  if (before) {
    const doneBefore = before.state === "idle" ? 0 : before.done;
    const progressed = next.sync.state !== "idle" && next.sync.done > doneBefore;
    const finished = before.state !== "idle" && next.sync.state === "idle";
    if (progressed || finished) dataVersion.value += 1;
    if (finished) syncFinished.value += 1;
  }
  schedule();
}

/** Fetch the account now and adopt it. A failure keeps the previous state. */
export async function refresh() {
  stopTimer();
  const request = ++requests;
  try {
    const next = await getAhAccount();
    if (request === requests) {
      loadFailed.value = false;
      apply(next);
    }
  } catch {
    if (request === requests) {
      loadFailed.value = true;
      schedule();
    }
  }
}

function onVisibility() {
  if (document.visibilityState === "hidden") stopTimer();
  else void refresh();
}

/**
 * Watch the account's sync state for as long as the calling component is mounted.
 *
 * The first watcher checks the state once and later polls only while a sync is queued
 * or running and the tab is visible. With `fast`, the poll is quicker, for a page
 * that shows the progress. The shared state is cleared when the last watcher goes.
 *
 * :return: the account, whether the last fetch failed, `refresh` and `adopt`.
 */
export function useSyncWatch(fast = false) {
  onMounted(() => {
    watchers += 1;
    if (fast) fastWatchers += 1;
    if (watchers === 1) document.addEventListener("visibilitychange", onVisibility);
    if (watchers === 1 || fast) void refresh();
    else schedule();
  });
  onBeforeUnmount(() => {
    watchers -= 1;
    if (fast) fastWatchers -= 1;
    if (watchers === 0) {
      stopTimer();
      requests += 1;
      document.removeEventListener("visibilitychange", onVisibility);
      account.value = null;
      loadFailed.value = false;
    } else schedule();
  });
  return { account, loadFailed, refresh, adopt };
}
