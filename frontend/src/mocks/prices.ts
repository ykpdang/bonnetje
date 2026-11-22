import type { Priced } from "../api/types";

/**
 * The derived price fields of a mock line, worked out the way the backend does
 * (bonnetje.prices and bonnetje.sizes), for the size forms the mock data uses.
 */

interface Bought {
  quantity: number;
  weight_amount: number | null;
  weight_unit: string | null;
  unit_price_cents: number | null;
  amount_cents: number;
  sales_unit_size: string | null;
}

const UNITS: Record<string, [number, "g" | "ml"]> = {
  g: [1, "g"], gr: [1, "g"], gram: [1, "g"], kg: [1000, "g"], kilo: [1000, "g"],
  ml: [1, "ml"], cl: [10, "ml"], l: [1000, "ml"], liter: [1000, "ml"],
};

const SIZE = /^(?:(?:ca\.?|circa)\s*)?((?:los\s+)?per\s+)?(?:(\d+)\s*x\s*)?(\d+(?:[.,]\d+)?)?\s*([a-z]+)$/;

/**
 * Read a weight or volume from a sales unit size.
 *
 * :param text: the size, for example "500 g" or "los per 500 g".
 * :return: grams or millilitres; null for pieces or other text.
 */
export function parseSize(text: string | null): { amount: number; unit: "g" | "ml" } | null {
  const m = text?.toLowerCase().trim().replace(/\s+/g, " ").match(SIZE);
  if (!m || !(m[4] in UNITS)) return null;
  if (m[3] === undefined && (m[1] === undefined || m[2] !== undefined)) return null;
  const [factor, unit] = UNITS[m[4]];
  const amount = Number((m[3] ?? "1").replace(",", ".")) * factor * Number(m[2] ?? 1);
  return amount > 0 ? { amount, unit } : null;
}

/**
 * Fill in the derived price fields of a mock line.
 *
 * :param b: what the line bought.
 * :return: the line's Priced fields.
 */
export function priced(b: Bought): Priced {
  const weighed = b.weight_amount !== null;
  const kg = b.weight_unit?.toUpperCase() === "KG" ? b.weight_amount : null;
  let shelf: number | null;
  if (weighed) shelf = b.unit_price_cents ?? (kg ? Math.round(b.amount_cents / kg) : null);
  else shelf = b.unit_price_cents ?? (b.quantity > 0 ? Math.round(b.amount_cents / b.quantity) : null);
  const size = parseSize(b.sales_unit_size);
  let perUnit: number | null = null;
  let unit: "kg" | "l" | null = null;
  if (shelf !== null && weighed) [perUnit, unit] = [shelf, "kg"];
  else if (shelf !== null && size) [perUnit, unit] = [Math.round((shelf * 1000) / size.amount), size.unit === "g" ? "kg" : "l"];
  let perSize: number | null = shelf;
  if (weighed) perSize = shelf !== null && size?.unit === "g" ? Math.round((shelf * size.amount) / 1000) : null;
  return {
    unit_price_cents: b.unit_price_cents,
    amount_cents: b.amount_cents,
    sales_unit_size: b.sales_unit_size,
    shelf_price_cents: shelf,
    price_per_size_cents: perSize,
    price_per_unit_cents: perUnit,
    price_unit: unit,
  };
}
