import {
  checkUser,
  findStored,
  forgetStoredAnswers,
  ME_PATH,
  recall,
  remember,
  showStored,
  type StoredAnswer,
} from "./storedAnswers";

/** Error raised for any non-2xx API response. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    message: string,
    /** Extra fields of the error body, such as the keys the API refused. */
    public body: Record<string, unknown> = {},
    /** Seconds from the Retry-After header, or null without one. */
    public retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface RequestOptions {
  /** Query parameters; URLSearchParams can repeat a key. */
  params?: Record<string, string> | URLSearchParams;
  json?: unknown;
  form?: FormData;
}

/** Pages that work without a session; a 401 there never sends the browser away. */
export const PUBLIC_PATHS = ["/login", "/setup", "/register", "/reset-password"];

/** Whether a path is one of the pages that work without a session. */
export function isPublicPath(path: string): boolean {
  return PUBLIC_PATHS.some((p) => path === p || path.startsWith(`${p}/`));
}

/**
 * Keep a path to return to after login only when it stays on this site.
 *
 * :return: the path, or the start page under the base path for anything a browser could read as another host.
 */
export function safeNext(value: string | null | undefined): string {
  const start = import.meta.env.BASE_URL;
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return start;
  if ([...value].some((c) => c.charCodeAt(0) < 0x20 || c.charCodeAt(0) === 0x7f)) return start;
  return value;
}

/**
 * Where to log in, returning to `next` afterwards.
 *
 * The app's own login page, under the base path, when the server has local accounts
 * or still needs its first admin; else the server's /auth/login, which goes to the
 * login provider (or logs in at once in dev mode).
 *
 * :param next: The address to return to, base path included.
 * :return: the address to send the browser to.
 */
export async function loginTarget(next: string): Promise<string> {
  const base = import.meta.env.BASE_URL;
  const query = `next=${encodeURIComponent(next)}`;
  try {
    const res = await fetch("/auth/config", { credentials: "same-origin" });
    if (res.ok) {
      const config = (await res.json()) as { methods?: string[]; setup_required?: boolean };
      if (config.setup_required) return `${base}setup`;
      if (config.methods?.includes("local")) return `${base}login?${query}`;
    }
  } catch {
    // Without the config, the server's login is the safe choice.
  }
  return `/auth/login?${query}`;
}

/** Send the browser to log in, unless it is on a page that works without a session. */
async function goToLogin() {
  const { pathname, search } = window.location;
  const base = import.meta.env.BASE_URL;
  const route = pathname.startsWith(base) ? `/${pathname.slice(base.length)}` : pathname;
  if (isPublicPath(route)) return;
  window.location.assign(await loginTarget(pathname + search));
}

/** Whether a response carries JSON. */
function isJson(res: Response): boolean {
  return /^application\/json\b/i.test(res.headers.get("Content-Type") ?? "");
}

/** How long a GET with a stored answer waits for the network before it uses that answer. */
const SLOW_MS = 5000;

/**
 * Fetch, but use the stored answer of url when the network has not answered
 * within SLOW_MS; the request is then aborted. Without a stored answer it waits
 * as long as the network takes.
 *
 * :return: the response, or the stored answer.
 * :raises TypeError: when the server cannot be reached first.
 */
function fetchOrStored(url: string, init: RequestInit): Promise<{ res: Response } | { stored: StoredAnswer }> {
  const controller = new AbortController();
  const sent = fetch(url, { ...init, signal: controller.signal });
  return new Promise((resolve, reject) => {
    let done = false;
    const timer = setTimeout(async () => {
      const stored = await findStored(url);
      if (done || !stored) return;
      done = true;
      controller.abort();
      showStored(stored);
      resolve({ stored });
    }, SLOW_MS);
    sent.then(
      (res) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve({ res });
      },
      (error: unknown) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

/**
 * Send an API request.
 *
 * Non-GET requests carry the CSRF header. A 401 from the API deletes the stored
 * answers and sends the browser to log in, returning to the current path
 * afterwards. A 401 from /auth/ (a wrong password) is only raised.
 *
 * The JSON answers of GET requests to /api/ are stored on the device. When such
 * a request cannot reach the server, or gets no answer within SLOW_MS while an
 * answer is stored, the stored answer of the same address is returned instead.
 * The demo neither stores nor returns stored answers.
 *
 * :return: the parsed JSON body, or undefined for an empty response.
 * :raises ApiError: for any non-2xx status.
 * :raises TypeError: when the server cannot be reached and nothing is stored.
 */
export function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
  const answer = send<T>(method, path, opts);
  if (method === "GET" && path === ME_PATH) checkUser(answer);
  return answer;
}

async function send<T>(method: string, path: string, opts: RequestOptions): Promise<T> {
  let url = path;
  if (opts.params) {
    url += "?" + new URLSearchParams(opts.params).toString();
  }
  // The demo makes up new data on every load, so an answer of an earlier load would not fit.
  const storable = import.meta.env.VITE_DEMO !== "1" && method === "GET" && path.startsWith("/api/");
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-Requested-With"] = "bonnetje";
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) {
    body = opts.form;
  }

  const init: RequestInit = { method, headers, body, credentials: "same-origin" };
  let res: Response;
  try {
    const answer = storable ? await fetchOrStored(url, init) : { res: await fetch(url, init) };
    if ("stored" in answer) return answer.stored.body as T;
    res = answer.res;
  } catch (error) {
    const stored = storable ? await recall(url) : undefined;
    if (stored) return stored.body as T;
    throw error;
  }

  if (res.status === 401 && !path.startsWith("/auth/")) {
    // The session has ended, as on logout; its stored data must not outlive it.
    await forgetStoredAnswers();
    await goToLogin();
  }
  if (!res.ok) {
    let detail = "unknown";
    let message = res.statusText;
    let body: Record<string, unknown> = {};
    try {
      const data = await res.json();
      body = data;
      detail = data.detail ?? detail;
      message = data.message ?? message;
    } catch {
      // Body is not JSON; keep the defaults.
    }
    const wait = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, detail, message, body, Number.isFinite(wait) && wait > 0 ? wait : null);
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (storable && text && isJson(res)) remember(url, data);
  return data as T;
}
