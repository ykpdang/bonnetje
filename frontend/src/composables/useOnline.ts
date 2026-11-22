import { computed, onBeforeUnmount, ref, type ComputedRef, type Ref } from "vue";
import { useI18n } from "vue-i18n";
import { storedSince } from "../api/storedAnswers";
import { formatDayTime, formatTime } from "../lib/format";
import { amsterdamDay } from "../lib/periods";
import { useToday } from "./useToday";

/** Whether the browser reports a network connection. */
export function useOnline(): Ref<boolean> {
  const online = ref(navigator.onLine);
  const up = () => (online.value = true);
  const down = () => (online.value = false);
  window.addEventListener("online", up);
  window.addEventListener("offline", down);
  onBeforeUnmount(() => {
    window.removeEventListener("online", up);
    window.removeEventListener("offline", down);
  });
  return online;
}

/**
 * The text of the offline banner, or null while there is a connection and
 * everything shown is fresh.
 *
 * While stored data is shown, it says when the oldest of it arrived: the time,
 * with the day when that was not today.
 */
export function useOfflineNotice(): ComputedRef<string | null> {
  const online = useOnline();
  const today = useToday();
  const { t } = useI18n();
  return computed(() => {
    if (storedSince.value === null) return online.value ? null : t("offline.message");
    const iso = new Date(storedSince.value).toISOString();
    const time = amsterdamDay(iso) === today.value ? formatTime(iso) : formatDayTime(iso, today.value);
    return t("offline.storedData", { time });
  });
}
