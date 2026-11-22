import type { SavingsKind, SavingsTotals, StapleOffer } from "../api/types";

/** The kinds that saved anything, biggest first. */
export function shownKinds(totals: SavingsTotals): SavingsKind[] {
  return totals.kinds.filter((k) => k.saved_cents > 0).sort((a, b) => b.saved_cents - a.saved_cents);
}

/**
 * What the discounts took off, as a whole percentage of what the receipts
 * would have cost without them; null when nothing was spent or saved.
 */
export function savedShare(totals: SavingsTotals): number | null {
  const before = totals.spent_cents + totals.saved_cents;
  return totals.saved_cents > 0 && before > 0 ? Math.round((totals.saved_cents / before) * 100) : null;
}

/** The price with an offer, when the offer lowers it. */
export function offerPrice(offer: StapleOffer): number | null {
  const { was_cents: was, now_cents: now } = offer;
  return now !== null && (was === null || now < was) ? now : null;
}
