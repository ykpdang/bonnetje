import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";
import { deviceStore, indexedDbStore } from "../../src/lib/offlineStore";

/**
 * The IndexedDB store against fake-indexeddb. Each test gets an empty
 * IndexedDB of its own; tests/setup.ts takes the stub away afterwards.
 */
beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
});

const answer = { body: [{ id: 1, name: "Melk" }], storedAt: Date.parse("2026-11-23T13:32:00Z") };

describe("indexedDbStore", () => {
  it("returns what was stored under the same user and address", async () => {
    const store = indexedDbStore("test");
    await store.set("a /api/lines?from=2026-11-01", answer);
    await expect(store.get("a /api/lines?from=2026-11-01")).resolves.toEqual(answer);
  });

  it("keeps what was stored for a new connection to the same database", async () => {
    await indexedDbStore("test").set("a /api/me", answer);
    await expect(indexedDbStore("test").get("a /api/me")).resolves.toEqual(answer);
  });

  it("returns a copy, so changing it leaves the stored value alone", async () => {
    const store = indexedDbStore("test");
    await store.set("a /api/me", answer);
    const copy = (await store.get("a /api/me")) as typeof answer;
    copy.body[0].name = "Kaas";
    await expect(store.get("a /api/me")).resolves.toEqual(answer);
  });

  it("misses for another user or another address", async () => {
    const store = indexedDbStore("test");
    await store.set("a /api/lines?from=2026-11-01", answer);
    await expect(store.get("b /api/lines?from=2026-11-01")).resolves.toBeUndefined();
    await expect(store.get("a /api/lines?from=2026-10-01")).resolves.toBeUndefined();
  });

  it("replaces the value under a key", async () => {
    const store = indexedDbStore("test");
    await store.set("user", "a");
    await store.set("user", "b");
    await expect(store.get("user")).resolves.toBe("b");
  });

  it("is empty after clear", async () => {
    const store = indexedDbStore("test");
    await store.set("user", "a");
    await store.set("a /api/me", answer);
    await store.clear();
    await expect(store.get("user")).resolves.toBeUndefined();
    await expect(store.get("a /api/me")).resolves.toBeUndefined();
  });

  it("rejects every call when the browser has no IndexedDB", async () => {
    vi.stubGlobal("indexedDB", undefined);
    const store = indexedDbStore("test");
    await expect(store.get("user")).rejects.toThrow();
    await expect(store.set("user", "a")).rejects.toThrow();
    await expect(store.clear()).rejects.toThrow();
  });
});

describe("deviceStore", () => {
  it("uses IndexedDB when the browser has it", async () => {
    await deviceStore("test").set("user", "a");
    await expect(indexedDbStore("test").get("user")).resolves.toBe("a");
  });

  it("keeps values in memory when the browser has no IndexedDB", async () => {
    vi.stubGlobal("indexedDB", undefined);
    const store = deviceStore("test");
    await store.set("a /api/me", answer);
    await expect(store.get("a /api/me")).resolves.toEqual(answer);
    await store.clear();
    await expect(store.get("a /api/me")).resolves.toBeUndefined();
  });
});
