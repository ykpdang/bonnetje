import { flushPromises } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import { nextTick } from "vue";
import { useAsync } from "../../src/composables/useAsync";
import { dataVersion } from "../../src/composables/useSyncWatch";

/** A function whose calls finish only when the test says so. */
function controlled() {
  const calls: { resolve: (v: string) => void; reject: (e: Error) => void }[] = [];
  const fn = () =>
    new Promise<string>((resolve, reject) => {
      calls.push({ resolve, reject });
    });
  return { fn, calls };
}

describe("useAsync", () => {
  it("clears an earlier error when a reload succeeds", async () => {
    const { fn, calls } = controlled();
    const state = useAsync(fn);
    calls[0].reject(new Error("down"));
    await flushPromises();
    expect(state.error.value).not.toBeNull();
    void state.reload();
    calls[1].resolve("fresh");
    await flushPromises();
    expect(state.error.value).toBeNull();
    expect(state.data.value).toBe("fresh");
  });

  it("runs a silent reload that came during a normal load once that load is done", async () => {
    const { fn, calls } = controlled();
    useAsync(fn, [], true);
    await nextTick();
    dataVersion.value += 1;
    await nextTick();
    // The silent reload waits: only the first load runs.
    expect(calls).toHaveLength(1);
    calls[0].resolve("first");
    await flushPromises();
    expect(calls).toHaveLength(2);
  });
});
