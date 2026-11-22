import { readonly, ref, type Ref } from "vue";
import { msUntilNextDay, todayAmsterdam } from "../lib/periods";

/** A margin after midnight, so the timer never fires just before the day changes. */
const MARGIN_MS = 1000;

let today: Ref<string> | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;

function refresh() {
  if (today) today.value = todayAmsterdam();
  schedule();
}

function schedule() {
  clearTimeout(timer);
  timer = setTimeout(refresh, msUntilNextDay() + MARGIN_MS);
}

function onVisibility() {
  if (document.visibilityState === "visible") refresh();
}

/** Stop tracking the day, so the next caller starts from the current date. */
export function stopToday() {
  clearTimeout(timer);
  timer = undefined;
  today = null;
  document.removeEventListener("visibilitychange", onVisibility);
}

/**
 * Today's date in Amsterdam, as `YYYY-MM-DD`, shared by every caller.
 *
 * It changes at midnight, and is checked again when the tab becomes visible,
 * because timers do not run while a phone sleeps.
 */
export function useToday(): Readonly<Ref<string>> {
  if (!today) {
    today = ref(todayAmsterdam());
    schedule();
    document.addEventListener("visibilitychange", onVisibility);
  }
  return readonly(today);
}
