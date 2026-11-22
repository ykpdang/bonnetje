import { computed, type Ref } from "vue";
import { getHousehold } from "../api/endpoints";
import { useAsync } from "./useAsync";
import { householdIdOf } from "./useScope";

/**
 * The household a scope points at, with its members. Loads nothing for `me`.
 */
export function useHousehold(scope: Ref<string>) {
  const household = useAsync(async () => {
    const id = householdIdOf(scope.value);
    return id === null ? null : getHousehold(id);
  }, [scope]);

  const isHousehold = computed(() => householdIdOf(scope.value) !== null);

  /** Display names by user id. */
  const memberNames = computed(
    () => new Map((household.data.value?.members ?? []).map((m) => [m.user_id, m.display_name])),
  );

  return { household, isHousehold, memberNames };
}
