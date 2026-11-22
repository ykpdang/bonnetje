import { ref, watch, type Ref, type WatchSource } from "vue";
import { ApiError } from "../api/client";
import { dataVersion, syncFinished } from "./useSyncWatch";

/**
 * Run an async function now and again whenever a dependency changes.
 * A response that arrives after a newer call started is ignored.
 *
 * With `live`, the function also runs again when a running sync brings in new
 * data. That reload is silent: the old data stays, `loading` stays false, and a
 * failure is ignored. With `live` set to "finished", it runs again only when a
 * sync has finished, not on each bump of its progress.
 */
export function useAsync<T>(fn: () => Promise<T>, deps: WatchSource[] = [], live: boolean | "finished" = false) {
  const data = ref<T | null>(null) as Ref<T | null>;
  const error = ref<ApiError | null>(null);
  const loading = ref(false);
  let latest = 0;
  // A silent reload asked for while a normal load runs waits for it, then runs.
  let reloadAfter = false;

  async function load(silent: boolean) {
    if (silent && loading.value) {
      reloadAfter = true;
      return;
    }
    const id = ++latest;
    if (!silent) {
      loading.value = true;
      error.value = null;
    }
    try {
      const result = await fn();
      if (id === latest) {
        data.value = result;
        error.value = null;
      }
    } catch (e) {
      if (id === latest && !silent) {
        error.value = e instanceof ApiError ? e : new ApiError(0, "unknown", String(e));
      }
    } finally {
      if (id === latest) loading.value = false;
    }
    if (reloadAfter && !loading.value) {
      reloadAfter = false;
      await load(true);
    }
  }

  const reload = () => load(false);

  watch(deps, reload, { immediate: true });
  if (live) watch(live === "finished" ? syncFinished : dataVersion, () => load(true));

  return { data, error, loading, reload };
}
