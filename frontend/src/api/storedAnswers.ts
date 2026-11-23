import { readonly, ref } from "vue";
import { offlineStore } from "../lib/offlineStore";

/**
 * The last answer of each API address, kept on the device so the app can show
 * it without a connection.
 *
 * Answers are stored per user, under "<user id> <address>". The user is the one
 * the latest answer of /api/me named; when it names another user, everything
 * stored is deleted first. The "user" entry keeps that id, so an app started
 * without a connection knows whose answers to read.
 */

export const ME_PATH = "/api/me";
const USER_KEY = "user";

export interface StoredAnswer {
  body: unknown;
  /** When the answer arrived, in milliseconds since 1970. */
  storedAt: number;
}

const since = ref<number | null>(null);
/**
 * When the oldest stored answer in use arrived, in milliseconds since 1970, or
 * null while no stored answer is in use. A fresh answer sets it back to null.
 */
export const storedSince = readonly(since);

/** The id of the user the stored answers belong to; undefined until read from the store. */
let user: string | null | undefined;
/** The latest request for /api/me; stored answers of other addresses are read after it is done. */
let userCheck: Promise<unknown> | null = null;
/** Store work runs one job at a time, so a change of user is done before the next read or write. */
let queue: Promise<unknown> = Promise.resolve();

function inTurn<T>(job: () => Promise<T>): Promise<T> {
  const result = queue.then(job);
  queue = result.catch(() => undefined);
  return result;
}

async function storedUser(): Promise<string | null> {
  if (user === undefined) {
    const value = await offlineStore.get(USER_KEY);
    user = typeof value === "string" ? value : null;
  }
  return user;
}

/** Make id the user of the store, deleting the answers of any other user. */
async function switchUser(id: string) {
  if ((await storedUser()) === id) return;
  user = null;
  await offlineStore.clear();
  await offlineStore.set(USER_KEY, id);
  user = id;
}

function isStoredAnswer(value: unknown): value is StoredAnswer {
  if (typeof value !== "object" || value === null) return false;
  return "body" in value && typeof (value as StoredAnswer).storedAt === "number";
}

/**
 * Note that a request for /api/me is under way, so that reading stored answers
 * waits until it is known whose they are.
 */
export function checkUser(request: Promise<unknown>) {
  userCheck = request.catch(() => undefined);
}

/**
 * Store a fresh answer of address (path and query) for the current user. An
 * answer of /api/me first makes its user the current one.
 *
 * Storing never fails: without storage the app works as before, only not
 * without a connection.
 */
export function remember(address: string, body: unknown) {
  since.value = null;
  const answer: StoredAnswer = { body, storedAt: Date.now() };
  inTurn(async () => {
    if (address === ME_PATH) {
      const id = (body as { id?: unknown } | null)?.id;
      if (typeof id !== "string") return;
      await switchUser(id);
    }
    const id = await storedUser();
    if (id) await offlineStore.set(`${id} ${address}`, answer);
  }).catch(() => undefined);
}

/**
 * The stored answer of address for the current user, without using it.
 *
 * :return: the answer, or undefined when none is stored or storage fails.
 */
export async function findStored(address: string): Promise<StoredAnswer | undefined> {
  if (address !== ME_PATH && userCheck) await userCheck;
  let found: unknown;
  try {
    found = await inTurn(async () => {
      const id = await storedUser();
      return id ? offlineStore.get(`${id} ${address}`) : undefined;
    });
  } catch {
    return undefined;
  }
  return isStoredAnswer(found) ? found : undefined;
}

/** Note that a stored answer is shown: storedSince becomes no later than when it arrived. */
export function showStored(answer: StoredAnswer) {
  since.value = since.value === null ? answer.storedAt : Math.min(since.value, answer.storedAt);
}

/**
 * The stored answer of address for the current user, noted as shown.
 *
 * :return: the answer, or undefined when none is stored or storage fails.
 */
export async function recall(address: string): Promise<StoredAnswer | undefined> {
  const found = await findStored(address);
  if (found) showStored(found);
  return found;
}

/** Delete every stored answer, as on logout. */
export async function forgetStoredAnswers(): Promise<void> {
  since.value = null;
  userCheck = null;
  await inTurn(async () => {
    user = null;
    await offlineStore.clear();
  }).catch(() => undefined);
}
