import { ref, type Ref } from "vue";
import { ApiError } from "../api/client";
import { getMe } from "../api/endpoints";
import type { Me } from "../api/types";

const me = ref<Me | null>(null) as Ref<Me | null>;
let pending: Promise<Me> | null = null;

/**
 * Fetch the current user and share the result with every caller.
 *
 * :return: the user.
 * :raises ApiError: when the request fails.
 */
function fetchMe(): Promise<Me> {
  const request = getMe().then((value) => {
    me.value = value;
    return value;
  });
  pending = request;
  request.catch(() => {
    if (pending === request) pending = null;
  });
  return request;
}

/**
 * Wait until the current user is known.
 *
 * :return: false when the visitor is not logged in (the browser is then on its way to
 *     log in), else true, also when loading the user failed for another reason.
 */
export async function checkLoggedIn(): Promise<boolean> {
  if (me.value) return true;
  try {
    await (pending ?? fetchMe());
    return true;
  } catch (error) {
    return !(error instanceof ApiError && error.status === 401);
  }
}

/** Forget the shared user, so the next caller fetches it again. */
export function clearMe() {
  me.value = null;
  pending = null;
}

/**
 * The current user, fetched once and shared by every caller.
 *
 * `fetch` loads the user again, for pages that need the latest households,
 * and raises when that fails. `reload` does the same but never raises.
 */
export function useMe() {
  if (!pending) fetchMe().catch(() => undefined);
  return {
    me,
    fetch: fetchMe,
    reload: () => fetchMe().then(
      () => undefined,
      () => undefined,
    ),
  };
}
