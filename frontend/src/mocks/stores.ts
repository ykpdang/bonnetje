import type { RequestHandler } from "msw";
import type { MyStore, StoreInfo, StoreStatus } from "../api/types";
import type { MockDb } from "./db";
import { bodyOf, fail, invalid, json, noContent, route } from "./route";

/** The stores AH's store search knows in the mock, nearest to 1012 AB first. */
export const DEFAULT_STORES: StoreInfo[] = [
  {
    id: 1001,
    name: "Amsterdam Marktplein",
    street: "Marktplein",
    house_number: "2",
    house_number_extra: null,
    postal_code: "1012AB",
    city: "Amsterdam",
  },
  {
    id: 1301,
    name: "Amsterdam Centrum",
    street: "Centrum",
    house_number: "30",
    house_number_extra: "02",
    postal_code: "3704HG",
    city: "Amsterdam",
  },
  {
    id: 8758,
    name: "Amsterdam Noord",
    street: "Noord",
    house_number: "232",
    house_number_extra: null,
    postal_code: "3708DL",
    city: "Amsterdam",
  },
];

const storesOf = (db: MockDb) => db.stores ?? DEFAULT_STORES;

/** The store the viewer chose, or null; null too while "my store" is off. */
export function viewerStore(db: MockDb, viewer: string): StoreInfo | null {
  if (db.storesAvailable === false) return null;
  const id = db.myStores?.[viewer];
  return storesOf(db).find((s) => s.id === id) ?? null;
}

/**
 * Whether the viewer's store carries a product.
 *
 * db.assortment gives the answer per store and product; without an entry the mock
 * makes one up from the ids, so every product has an answer.
 *
 * :return: true or false, or null when the viewer chose no store.
 */
export function inViewerStore(db: MockDb, viewer: string, webshopId: number): boolean | null {
  const store = viewerStore(db, viewer);
  if (store === null) return null;
  const known = db.assortment?.[store.id]?.[webshopId];
  return known === undefined ? (webshopId + store.id) % 5 !== 0 : known;
}

/** What the product page says about the viewer's store, or null. */
export function storeStatus(db: MockDb, viewer: string, webshopId: number): StoreStatus | null {
  const store = viewerStore(db, viewer);
  const carried = inViewerStore(db, viewer, webshopId);
  if (store === null || carried === null) return null;
  return { in_store: carried, checked_at: db.now, store };
}

/**
 * Handlers for the user's own store.
 *
 * :return: the handlers, over the stores of `db`.
 */
export function storeHandlers(db: MockDb): RequestHandler[] {
  const mine = (db: MockDb, viewer: string): MyStore => ({
    available: db.storesAvailable !== false,
    store: db.storesAvailable === false ? null : viewerStore(db, viewer),
  });
  const off = () => fail(409, "stores_off", "Choosing a store is switched off on this instance");
  return [
    route(db, "get", "/api/store", ({ db, viewer }) => json(mine(db, viewer))),

    route(db, "get", "/api/store/search", ({ db, url }) => {
      if (db.storesAvailable === false) off();
      const q = (url.searchParams.get("q") ?? "").trim();
      if (q.length < 2 || !/[\p{L}\p{N}]/u.test(q)) invalid("Search for a postal code or a place");
      const digits = q.replace(/\s/g, "").slice(0, 4);
      const word = q.toLowerCase();
      // A postal code finds every store, nearest first; a place finds the stores there.
      const found = /^\d{4}/.test(digits)
        ? storesOf(db)
        : storesOf(db).filter((s) => (s.city ?? "").toLowerCase().includes(word));
      return json(found);
    }),

    route(db, "put", "/api/store", async ({ db, viewer, request }) => {
      if (db.storesAvailable === false) off();
      const body = await bodyOf(request);
      const store = storesOf(db).find((s) => s.id === body.store_id);
      if (!store) fail(404, "not_found", "AH knows no such store");
      db.myStores = { ...db.myStores, [viewer]: store!.id };
      return json(mine(db, viewer));
    }),

    route(db, "delete", "/api/store", ({ db, viewer }) => {
      const { [viewer]: _, ...rest } = db.myStores ?? {};
      db.myStores = rest;
      return noContent();
    }),
  ];
}
