import { afterEach, describe, expect, it, vi } from "vitest";
import { useToday } from "../../src/composables/useToday";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useToday", () => {
  it("moves to the next day at midnight in Amsterdam", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-11-21T22:58:00Z")); // 23:58 in Amsterdam
    const today = useToday();
    expect(today.value).toBe("2026-11-21");
    await vi.advanceTimersByTimeAsync(3 * 60_000);
    expect(today.value).toBe("2026-11-22");
  });

  it("checks the day again when the tab becomes visible", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-11-21T12:00:00Z"));
    const today = useToday();
    vi.setSystemTime(new Date("2026-11-25T12:00:00Z"));
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(today.value).toBe("2026-11-25");
  });
});
