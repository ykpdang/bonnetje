import { ref, type Ref } from "vue";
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
