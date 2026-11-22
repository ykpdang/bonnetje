import { onBeforeUnmount, onMounted, ref } from "vue";
import { daysIn, periodFor, shiftPeriod, type Period } from "../lib/periods";
import { useScope } from "./useScope";
import { useToday } from "./useToday";

/** Whether the search dialog is open. */
export const searchOpen = ref(false);
/** Whether the list of keyboard shortcuts is open. */
export const helpOpen = ref(false);

/** Whether the key press happens in a field where letters are text. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  return ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** Whether a dialog or popup is open, which takes the keyboard for itself. */
export function dialogIsOpen(): boolean {
  return document.querySelector('[role="dialog"], [role="alertdialog"]') !== null;
}

/** Whether a shortcut that is a plain key may run for this key press. */
function plainKeyAllowed(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.isComposing) return false;
  return !isTyping(event.target) && !dialogIsOpen();
}

/**
 * Open the search with Ctrl+K or Cmd+K (also while typing) and "/", and the
 * list of shortcuts with "?". Active while the calling component is mounted.
 */
export function useGlobalShortcuts() {
  function onKeydown(event: KeyboardEvent) {
    if (event.defaultPrevented) return;
    const key = event.key.toLowerCase();
    if ((event.ctrlKey || event.metaKey) && !event.altKey && key === "k") {
      if (searchOpen.value) {
        event.preventDefault();
        searchOpen.value = false;
      } else if (!dialogIsOpen()) {
        event.preventDefault();
        searchOpen.value = true;
      }
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey || !plainKeyAllowed(event)) return;
    if (event.key === "/") {
      event.preventDefault();
      searchOpen.value = true;
    } else if (event.key === "?") {
      event.preventDefault();
      helpOpen.value = true;
    }
  }
  onMounted(() => window.addEventListener("keydown", onKeydown));
  onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));
}

/** The period of the same kind that holds `today`; a range becomes as many days ending today. */
export function periodOfToday(current: Period, today: string): Period {
  if (current.kind !== "range") return periodFor(current.kind, today);
  const days = daysIn(current);
  const start = shiftPeriod({ kind: "range", start: today, end: today }, -(days - 1));
  return { kind: "range", start: start.start, end: today };
}

/**
 * Run `step` with -1 or 1 on the left and right arrow keys and `today` on "t".
 * Ignored while typing and while a dialog is open. Active while the calling
 * component is mounted.
 */
export function useStepShortcuts(step: (n: number) => unknown, today: () => unknown) {
  function onKeydown(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || !plainKeyAllowed(event)) return;
    if (event.key === "ArrowLeft") void step(-1);
    else if (event.key === "ArrowRight") void step(1);
    else if (event.key === "t") void today();
    else return;
    event.preventDefault();
  }
  onMounted(() => window.addEventListener("keydown", onKeydown));
  onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));
}

/**
 * Move the period with the arrow keys: left for the one before, right for the
 * next, and "t" for the one that holds today.
 */
export function usePeriodShortcuts() {
  const { period, step, jump } = useScope();
  const today = useToday();
  useStepShortcuts(step, () => jump(periodOfToday(period.value, today.value)));
}
