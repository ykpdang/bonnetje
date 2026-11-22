import type { StoreInfo } from "../api/types";

/**
 * A store's address in one line, for example "Marktplein 2, Amsterdam".
 *
 * A part AH did not give is left out, and the house number with it when the
 * street is missing; without street or city the store's name is used.
 */
export function storeAddress(store: StoreInfo): string {
  const number = [store.house_number, store.house_number_extra].filter(Boolean).join("-");
  const street = store.street ? [store.street, number].filter(Boolean).join(" ") : "";
  const line = [street, store.city].filter(Boolean).join(", ");
  return line || store.name || String(store.id);
}
