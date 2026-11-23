import { setupWorker } from "msw/browser";
import { amsterdamDay } from "../lib/periods";
import { handlers } from "../mocks/handlers";
import { generateDemo } from "./generate";
import type { DemoPattern } from "./pattern";
import pattern from "./pattern.json";

/**
 * Answer the app's requests in the browser, from receipts made up from the pattern file up to now.
 *
 * Each page load starts from fresh data, so changes last until the next reload.
 *
 * :raises Error: when the mock worker cannot start.
 */
export async function startDemo(): Promise<void> {
  const now = new Date().toISOString();
  const db = generateDemo(pattern as unknown as DemoPattern, amsterdamDay(now), 1, now);
  const worker = setupWorker(...handlers(db));
  await worker.start({
    serviceWorker: { url: `${import.meta.env.BASE_URL}mockServiceWorker.js` },
    onUnhandledFrame: "bypass",
    quiet: true,
  });
}
