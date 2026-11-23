import type { ProductFacts } from "../api/types";
import type { MockTaxonomyNode } from "../mocks/db";

/**
 * The pattern file the demo makes up its receipts from, as the backend's demo-profile command writes it.
 *
 * Days are counted back from the day the file was written (days ago), so the demo can end the history on any
 * day. Weekdays run from 0 (Monday) to 6 and hours from 0 to 23, in Amsterdam time. A trip is a receipt with at
 * least one line.
 */
export interface DemoPattern {
  version: 1;
  /** Days from the first trip to the day the file was written. */
  history_days: number;
  /** The categories the products use, with their ancestors. */
  taxonomy: MockTaxonomyNode[];
  products: DemoProduct[];
  trips: {
    per_week: number;
    /** Share of the trips on each weekday; 7 values. */
    weekday: number[];
    /** Share of the trips in each hour; 24 values. */
    hour: number[];
    /** Line counts of trips, sorted, taken evenly from all trips. */
    sizes: number[];
  };
  /** Share of the receipts that list payments with a deposit return among them. */
  deposit_return_share: number;
  /** Share of the lines without a known product. */
  unknown_line_share: number;
}

/** One product the user bought. */
export interface DemoProduct {
  key: number;
  webshop_id: number;
  hq_id: number;
  title: string;
  /** The receipt text. */
  name: string;
  brand: string | null;
  sales_unit_size: string | null;
  image_url: string | null;
  taxonomy_id: number | null;
  /** Bought by weight; prices are then per kg. */
  weighed: boolean;
  /** Deposit per item. */
  deposit_cents: number;
  /** Change points of the shelf price as [days ago, cents], oldest first; prices can go up and down. */
  prices: [number, number][];
  first_days_ago: number;
  last_days_ago: number;
  /** Share of the trips from the first to the last day that have the product. */
  trip_share: number;
  /** [quantity, share] of a line, for a product that is not weighed. */
  quantities: [number, number][];
  /** Weights in kg bought on a line, for a weighed product. */
  weights: number[];
  /** Share of the lines with a Bonus discount. */
  bonus_share: number;
  /** The mean discount as a fraction of the line's amount. */
  bonus_off: number;
  facts: ProductFacts | null;
}
