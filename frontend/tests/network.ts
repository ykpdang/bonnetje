import { flushPromises } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { server } from "../src/mocks/node";

/**
 * Make GET requests to /api/ fail as without a connection while `down` is
 * true. Handlers added after this one come first, so add it last.
 *
 * :return: the switch, with `down` false.
 */
export function apiConnection() {
  const connection = { down: false };
  server.use(http.get("/api/*", () => (connection.down ? HttpResponse.error() : undefined)));
  return connection;
}

/**
 * Requests that MSW has seen start and not yet finish. A response takes a
 * variable number of event loop turns, so a test that only flushes promises
 * checks too early on a slow machine.
 */
let pending = 0;
let onIdle: (() => void) | null = null;

const started = () => {
  pending += 1;
};
const ended = () => {
  pending = Math.max(0, pending - 1);
  if (pending === 0) onIdle?.();
};

/** Start counting requests, until the returned function is called. */
export function trackRequests() {
  server.events.on("request:start", started);
  server.events.on("request:end", ended);
  return () => {
    server.events.removeListener("request:start", started);
    server.events.removeListener("request:end", ended);
    pending = 0;
  };
}

/** Forget requests that were cut off, such as by a test that ended early. */
export function forgetRequests() {
  pending = 0;
  onIdle?.();
}

/**
 * Wait for a gate inside a handler that is held back on purpose, without
 * making `settled` wait for that request too.
 */
export async function held(gate: Promise<void>) {
  ended();
  await gate;
  started();
}

/**
 * Wait until every request that was started has been answered and its result
 * has been rendered, including requests started by that rendering.
 *
 * A request that is held back on purpose never finishes; flush promises
 * instead in a test that does that.
 */
export async function settled() {
  for (;;) {
    await flushPromises();
    if (pending > 0) {
      await new Promise<void>((resolve) => {
        onIdle = () => {
          onIdle = null;
          resolve();
        };
      });
      continue;
    }
    // A response counts as answered before the app has read its body, and reading
    // it takes a few event loop turns that differ between Node versions. Only
    // stop once no request starts during several turns in a row.
    let quiet = 0;
    while (pending === 0 && quiet < IDLE_TURNS) {
      await flushPromises();
      quiet += 1;
    }
    if (pending === 0) return;
  }
}

/** Event loop turns without a new request before the app counts as settled. */
const IDLE_TURNS = 5;
