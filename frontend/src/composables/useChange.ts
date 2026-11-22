import { ref } from "vue";

/**
 * Run changes that reload data afterwards, with one shared failure flag for a
 * "could not save" banner.
 */
export function useChange() {
  const failed = ref(false);

  /**
   * Run an action, then the reloads, whether or not the action failed.
   *
   * :param handle: called with the error of a failed action; when it returns
   *   true the page has shown its own message and the failure flag stays off.
   * :return: whether the action succeeded.
   */
  async function change(
    action: () => Promise<unknown>,
    reloads: (() => Promise<unknown>)[],
    handle?: (error: unknown) => boolean,
  ): Promise<boolean> {
    failed.value = false;
    let ok = true;
    try {
      await action();
    } catch (e) {
      ok = false;
      if (!handle?.(e)) failed.value = true;
    }
    await Promise.all(reloads.map((r) => r()));
    return ok;
  }

  return { failed, change };
}
