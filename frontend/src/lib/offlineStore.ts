/**
 * A small key-value store on the device, for data the app shows without a
 * connection.
 *
 * Browsers keep it in IndexedDB. Without IndexedDB, as in the tests, it lives
 * in memory and is gone on reload.
 */
export interface KeyValueStore {
  /** :return: the value stored under key, or undefined. */
  get(key: string): Promise<unknown>;
  set(key: string, value: unknown): Promise<void>;
  /** Delete every key. */
  clear(): Promise<void>;
}

/** A store in memory. Values are copied in and out, as IndexedDB does. */
export function memoryStore(): KeyValueStore {
  const values = new Map<string, unknown>();
  return {
    get: async (key) => structuredClone(values.get(key)),
    set: async (key, value) => void values.set(key, structuredClone(value)),
    clear: async () => values.clear(),
  };
}

const OBJECT_STORE = "values";

/**
 * A store in the IndexedDB database `name`, with one object store of values by key.
 *
 * :raises DOMException: from any call, when the database cannot be opened or written.
 */
export function indexedDbStore(name: string): KeyValueStore {
  let opened: Promise<IDBDatabase> | null = null;

  function open(): Promise<IDBDatabase> {
    opened ??= new Promise((resolve, reject) => {
      const req = indexedDB.open(name, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(OBJECT_STORE);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    return opened;
  }

  /** Run one request in its own transaction; resolve once that transaction is complete. */
  async function run<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(OBJECT_STORE, mode);
      const req = work(tx.objectStore(OBJECT_STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  }

  return {
    get: (key) => run("readonly", (store) => store.get(key)),
    set: async (key, value) => void (await run("readwrite", (store) => store.put(value, key))),
    clear: async () => void (await run("readwrite", (store) => store.clear())),
  };
}

/** A store in the IndexedDB database `name` when the browser has IndexedDB, else in memory. */
export function deviceStore(name: string): KeyValueStore {
  return typeof indexedDB === "undefined" ? memoryStore() : indexedDbStore(name);
}

/** The app's store. */
export const offlineStore = deviceStore("bonnetje-offline");
